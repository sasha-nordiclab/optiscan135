# The driver and its command line

This is the reference for the `optiscan` command, for people working from a checkout.

## What it does

- the default scan: a pass over the whole holder at 3600 dpi, 48-bit colour,
  about 7 minutes (3.5 with `--exposure 1`) plus 15 s for the holder to come
  back. The sensor has two rows of 3600 pixels per inch, half a pixel apart
  across and two lines apart along. The normal scan reads both (sensor speed
  1, 10368 pixels a line, which Plustek's program never does) and averages
  each pair into one pixel, so a line has 5184 pixels with less noise;
  `optiscan/picture/wide.py` does the flat field and the alignment in
  software, and `sensor.raw` is deleted afterwards. `scan --ultra-resolution`
  keeps both rows (lines of 10368 pixels). Plustek's one row (sensor speed 2,
  `--sensor-speed 2`) is used by itself only where speed 1 cannot run:
  `prescan` and the 300 dpi preview, `--dpi` below 3600, `--vendor-levels`,
  `--open-light` (they need the chip's shading table and levels) and a whole
  pass with `--after-pass`; a line says so when that happens. Run on the
  scanner at speed 1: a whole pass and a scan frame by frame with a return
  after every frame (2026-12-08, six frames); in the editor (2026-12-11) a
  chain of averaged frames in one run at exposure 1, a frame in ultra
  resolution and a cancel mid-pass. Not run:
  `--per-channel` and `--ultra` at speed 1 (they now run there too, averaged).
  The editor has one Resolution choice: Ultra 7200 dpi (both rows kept,
  7200 along, the whole strip and frame by frame with OptiScan as at 3600:
  both run on the scanner 2026-12-11), 3600 dpi (the
  normal scan) and 1800 dpi, the normal scan with its pairs of lines averaged
  too (`wide.halve`), a smaller file of the same pass time and no more light
  than 3600 made smaller (on the scanner 2026-12-11). An ultra pass at 3600
  along is exported at 3600 like the normal one, which is why ultra goes with
  7200
- `scan --dpi 300|600|900|1200|1800` (2400 is another model's and is refused): a faster pass with fewer lines (17 s at
  300 dpi and `--exposure 1`), for a quick look at a strip. Written from the
  arithmetic of Plustek's driver; 300 dpi has run, 600 to 1800 have not
- `pass.raw` (1.1 GB, the data as the scanner sends it) and six 16-bit TIFF
  files, one per window of the holder, about 5100 x 3490 pixels each
- the pictures hold the raw linear values: no tone curve, no colour
  management, and a negative stays a negative; `tools/passes/positive.py` makes
  positives of a stored pass (a first version, tried on one strip)

Not done: a SANE or ICA backend; the slide holder (untested). All of the above is about the OpticFilm 135; the 135i, the
8200i and the 8300i have commands of their own; a step that has not run on such a scanner is sent only by a build made to try
it ("Other models" below).

## Requirements

- macOS, where it is made and used. The Linux and Windows builds start, but no scanner has been run with them; from the
  sources on Windows owners have run an 8200i SE (2026-12-20) and a 135i (2026-12-23): [linux-windows.md](linux-windows.md)
- Python 3.11 or newer, pyusb and libusb; numpy too (`.[picture]`) for the default `scan` and `session`, `oneway`, `prescan`
  and `meter`. `scan --sensor-speed 2` does without it
- Plustek's QuickScan Plus must not be running; it does not have to be
  installed

## Install

From a checkout (libusb from Homebrew: `brew install libusb`; [on Linux](linux-windows.md#from-the-sources-on-linux)):

```bash
python3 -m venv .venv && .venv/bin/pip install -e .
# extras: .[picture] (numpy), .[editor] (numpy, Pillow, scipy for app/ and tools/),
# .[bundled-libusb] (a libusb inside Python, instead of Homebrew's)
```

The Mac application installs with Homebrew (`brew install --cask sasha-nordiclab/optiscan/optiscan-135`, see the
README).

## A session

After `pip install .` the command is `optiscan`, for example `optiscan status`; the examples below run from a checkout.

The commands must follow each other in this order. Each one first reads the
scanner's state and sends nothing if it is not the state the step was tested
from.

```bash
.venv/bin/python -m optiscan status   # read-only, any time
.venv/bin/python -m optiscan start    # scanner just switched on; brings the holder to the slot if one is in
.venv/bin/python -m optiscan load     # waits for the holder to be pushed in, then draws it in
.venv/bin/python -m optiscan scan     # calibration, pass, holder back; writes local/scans/<time>/; then the holder comes out and the scanner goes to standby
```

`scan` makes its passes, and every fast holder move (`start`, `load`, `quit`,
the moves to a frame and the chip's return after a pass), in eighth steps
instead of the vendor's half steps: the motor is quieter. Plustek's driver
does not do this. Run on the scanner this way: whole passes at 3600
(2026-12-08) and 7200 (2026-12-11), passes frame by frame (`scan --plan`,
2026-12-08) and passes backwards (`oneway`, 2026-12-12). The load with the lamp
on has not been run. `scan --half-steps` makes the pass as the vendor does, and the global
`--half-step-moves` (before the command, e.g. `python -m optiscan
--half-step-moves load`) makes the moves as the vendor does. The editor makes them in half steps
unless told otherwise in its settings: an owner's 135i stalled in eighth steps on the long way home. Steps finer than
an eighth do not work on this scanner, and the motor current registers make no
audible difference.

`scan` also keeps the white lines of its calibration below full scale, so that
the scanner evens out the light across the film (Plustek's levels leave a fall
of 4 to 7 % towards the edges, and the balance of the channels differs by a few
per cent from scan to scan). Plustek's driver does not do this. Run twice on
one strip, once each way round: the two scans agree within 1 % from edge to
edge and in all three channels. It also leaves out the black level Plustek's driver
adds after its dark lines (about 1100 counts in the pictures, uneven across
the film); run so since 2026-12-07. `scan --vendor-levels` calibrates
as the vendor does.

`scan` gives every line of the pass twice the exposure of Plustek's pass, with
the arithmetic of Plustek's driver for its multi-exposure mode: 13 to 18 % less
noise in the dense parts of a negative (no change in the thin parts, where the
grain of the film is what shows), and a pass of 7 minutes. This is for
negatives: film that lets through more than about half of the open light is
cut off. `scan --exposure 1` makes the pass in 3.5 minutes with the vendor's
exposure. The option takes 1 to 8, also in between: whole passes have run at 1
and 2 only, passes of single frames at up to 12.

`scan --open-light` is for a pass over an empty holder: open light is brought
to three quarters of full scale instead of above it (Plustek's levels cut it
off), which shows the light and every pixel of the sensor as they are. Run
twice, 2026-12-07.

`prescan` is a quick look before the pass that counts: a pass at 300 dpi and
Plustek's exposure (17 s and the way back), the holder left inside, and then
for every frame the thinnest and the densest place and the longest exposure
the film can take before its thinnest place runs out of the converter's range
(`optiscan/film/meter.py`; `meter <pass.raw>` does the same for a stored pass). The
exposure is the one thing a pass can be given: there is one lamp and one line
period for the three colours, and the gains of the front end do not change the
noise. It also writes `preview.png`, the frames turned positive roughly, to
look at. `scan --after-pass --exposure N` is then the pass itself, started from
the state the prescan leaves; `scan --after-pass --plan <prescan directory>`
scans frame by frame instead, each frame with the exposure of the plan
(`--exposures 3,3,6,3,3,8` to give them by hand): one calibration, then for
every frame a fast move to it, a pass over it alone and the return of the
holder (`optiscan/plustek/sequences/framescan.py`; not a sequence of Plustek's). On the one strip
measured so far the exposure that cuts nothing off is the same for every
frame, because the deep shadows of every picture are clear film. `prescan`, `scan --after-pass` and the frame-by-frame scan have run on the scanner.

Three trials beyond what Plustek's program does, written from its driver
and its config. All have run (2026-12-07); the two of `calibrate` are
calibrations only, no scan has followed them:

- `scan --dpi 7200`: twice the lines along the holder (the holder moves half a
  line of the sensor per line, with the motor table of the pass with twice the
  exposure). The pictures average two lines; `pass.raw` is 2.25 GB.
- `calibrate --sensor-speed 1`: the calibration with the register set the
  config holds for a sensor read at 7200 per inch across, which no mode of this
  model uses. Nothing moves; it stores one white line of 10368 pixels, and
  `python3 tools/trials/sensorline.py <white-line.bin>` says whether the sensor gave
  10368 different pixels. It did: it has a second row, which `scan` now reads.
- `calibrate --channel-exposure 100,50,100`: one more white line with the
  chip's exposure per colour switched on (per cent for red, green, blue).
  Nothing moves. The sensor has a shutter per colour, but at the vendor's line
  period two colours can differ by 1.5 times at most, less than a negative
  wants (`meter` and `prescan` print the per cent); the vendor leaves this off.

`scan` ends with the `quit` step when the scan went well. `scan --keep` leaves
the holder inside; `quit` then brings it out.

Or all of it in one go, with the scanner just switched on:

```bash
.venv/bin/python -m optiscan session  # start, load (push the holder in when asked), scan, quit
```

Switch the scanner off and on before the next `start`: the start-up registers
sent to a scanner that is already initialised can run the motor on their own
(Plustek's application has the same fault).

Other commands:

```bash
.venv/bin/python -m optiscan eject      # brings the holder out; for one that is stuck, after the scanner was off for 30 s and on again
.venv/bin/python -m optiscan init       # start-up registers only, no motion
.venv/bin/python -m optiscan calibrate  # after load: front-end calibration only, nothing moves; no scan can follow it
.venv/bin/python -m optiscan frames local/scans/<time>/pass.raw   # cut a stored pass again, no scanner
.venv/bin/python -m optiscan meter local/scans/<time>/pass.raw    # frames of a stored pass and the exposure they can take, no scanner
.venv/bin/python tests/run.py                    # needs the editor extra: pip install -e '.[editor]'
```

If a command stops with a message, read it, look at the scanner, and switch the
scanner off and on before trying again.

## Other models

`python -m optiscan` looks which scanner is on USB and takes that model's commands. With two scanners plugged in it asks to
leave one. `status` reads any of them and lists the steps this build may send to it. Everything else is a step with a name
(`models.STEPS`) and is sent only when the step is in `models.PROVEN` (it has run on an owner's scanner: most of them have, so
`start` and `scan` move the carriage without further asking) or named in the environment, as an owner's trial does
(`OPTISCAN_TRIAL=8200i-fine`). What has run on a real one and what has not: `docs/plan.md`, item 3 for the 135i, 5.3 for the
others. Do not set the variable without a scanner's owner at its switch.

- **OpticFilm 135i** (`optiscan/plustek/model135i/of135i.py`): `stage` (reads only: where the scanner stands and what can start from there),
  `start`, `load`, `scan` (`--dpi 600|1200|1800|2400|3600|7200`, `--infrared` at 3600, `--keep`), `infrared` (one pass over
  the holder by the infrared light), `eject`, `quit`, `out` (a holder the scanner was switched on with, an inch at a time),
  `session`. The scan is the vendor's: half steps, exposure 1. A scan after another one, the holder still inside, needs the
  step `again` too, a load straight after an eject `reload`, 7200 `ultra`.
- **OpticFilm 8200i and 8300i** (`optiscan/plustek/model8200i/driver8200i.py`): `stage`, `start`, `scan` (one frame: `--dpi`, `--exposure`,
  `--infrared` for the frame by the infrared light alone, `--out`). The holder is pushed by hand, so there is no load and no
  eject. Their steps are `8200i-start`, `8200i-scan`, `8200i-infrared`, `8200i-restart` (a scanner that is started already),
  `8200i-home` (a carriage left away from home), `8200i-fine` (a pass in eighth steps, for a trial build only: not run yet),
  `8300i-start`, `8300i-scan`, `8300i-infrared`.

Each step leaves a folder with its log, every transfer in the format of `tools/usbtrace`, and a `.json` with the state before
and after. The second line of a log says what wrote it: the version, the commit ("+" after it when files were changed since) and
the time.

For a program, `driver.Driver().connect()` turns the object into the driver of the model it finds: `Driver` for a 135,
`driver135i.Driver135i`, or `editor8200i.Driver8200i` for an 8200i or 8300i; `close()` makes it a plain `Driver` again. A 135i
has the calls of a 135. What differs is asked, not assumed:

- `limits()`: `{"dpis", "longest_exposure", "whole_pass"}`; {} for a scanner fed by hand. A 135: 1800, 3600, 7200, exposure 12, a
  whole pass; a 135i: 1800 and 3600, exposure 8, frames only.
- `scan_frames` and `strip_frames` of a 135i return `notes`, a sentence for each exposure they had to change, and leave the
  exposure planned in the pass as `asked`.
- `stage()["holder"]` of a 135i: whether a holder is inside or at the slot, None when it cannot be told.
- `on_data` and the "data" events of `report` come in the thread that writes the files of a pass, not in the caller's; it has ended
  when the call returns. (An 8200i and an 8300i have no such thread.)
- `button()` gives a byte of `driver.BUTTONS`; Eject is any of `driver.EJECT_BYTES` (44, and 48 on one 135i).
- A scanner fed by hand (`by_hand`) has `prepare(say)` in place of start and load, `offers()` (resolutions, the longest
  exposure and the seconds at each, what is on no recording), `frame(dpi, exposure, infrared=, live=, say=)`, `way_out` (what
  the person does about a carriage left away), and its own `buttons`.

## Which file does what

Every file of the driver with a line on what it is for: [optiscan/README.md](../optiscan/README.md) and
[optiscan/plustek/README.md](../optiscan/plustek/README.md). The tools for stored passes, trials and recordings:
[tools/README.md](../tools/README.md).
