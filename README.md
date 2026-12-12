# NordicLab OptiScan 135

NordicLab OptiScan 135: work towards an open macOS driver for the Plustek OpticFilm 135 film scanner
(USB `07b3:1422`), written on macOS with Python, pyusb and libusb.

**State: experimental.** On one scanner, since 2026-12-07, these have run: start,
holder load, calibration, a whole pass (six frames), frame-by-frame scans with
`scan --after-pass` (no new load), `prescan` (300 dpi), `scan --dpi 7200`,
`scan --sensor-speed 1`, extra passes merged with `tools/merge.py`, eject and
quit, and the local editor (`app/`: connect, preview, scan frames, eject). Every step
repeats what Plustek's own driver sends, transfer for transfer, and is tested
against recordings of the vendor application; the exceptions are the step size
of the motor, the white level of the calibration and the exposure of the pass
(see "A session"). Not run on the scanner: `scan --dpi` 600 to 1800,
`scan --strip`, the slide holder, and the OpticFilm 135i (`07b3:1436`, no
access to one; `status` names the model and the rest refuses).

This is not a finished scanning program. It runs the scanner's motor without
the maker's software; a fault could leave the holder stuck or strain the
transport. Use it at your own risk. The project is not affiliated with Plustek.

## What it does

- one scan mode: a pass over the whole holder at 3600 dpi, 48-bit colour,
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
- `scan --dpi 300|600|900|1200|1800`: a faster pass with fewer lines (17 s at
  300 dpi and `--exposure 1`), for a quick look at a strip. Written from the
  arithmetic of Plustek's driver; 300 dpi has run, 600 to 1800 have not
- `pass.raw` (1.1 GB, the data as the scanner sends it) and six 16-bit TIFF
  files, one per window of the holder, about 5100 x 3490 pixels each
- the pictures hold the raw linear values: no tone curve, no colour
  management, and a negative stays a negative; `tools/positive.py` makes
  positives of a stored pass (a first version, tried on one strip)

Not done: a SANE or ICA backend; the 135i; the slide holder (untested).

## Requirements

- macOS (written and tested there; nothing else was tried)
- Python 3.11 or newer; the driver itself needs only pyusb and libusb
- Plustek's QuickScan Plus must not be running; it does not have to be
  installed

## Install

From a checkout (libusb from Homebrew: `brew install libusb`):

```bash
python3 -m venv .venv && .venv/bin/pip install -e .
# extras: .[picture] (numpy), .[editor] (numpy, Pillow, scipy for app/ and tools/),
# .[bundled-libusb] (a libusb inside Python, instead of Homebrew's)
```

No release is tagged yet, so `packaging/homebrew/optiscan.rb` is a draft with placeholder
checksums and cannot be used for a release. Until then install from a checkout
(above); once a tag and a tap exist, `brew install --HEAD` or a normal install will work.

## A session

After installation (`pip install .`, or the Homebrew formula in `packaging/homebrew`) the command is `optiscan`, for example `optiscan status`; the examples below run from a checkout.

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
does not do this. Run on the scanner: a whole pass (with half-step moves),
and the moves and the passes frame by frame (`scan --plan`), all gave the same
frames at the same places; a whole pass with the return in eighth steps, the
passes backwards and the load with the lamp on have not been run this way. `scan --half-steps` makes the pass as the vendor does,
`scan --quarter-steps` is the default of before, and the global
`--half-step-moves` (before the command, e.g. `python -m optiscan
--half-step-moves load`) makes the moves as the vendor does. Steps finer than
an eighth do not work on this scanner, and the motor current registers make no
audible difference.

`scan` also keeps the white lines of its calibration below full scale, so that
the scanner evens out the light across the film (Plustek's levels leave a fall
of 4 to 7 % towards the edges, and the balance of the channels differs by a few
per cent from scan to scan). Plustek's driver does not do this. Run twice on
one strip, once each way round: the two scans agree within 1 % from edge to
edge and in all three channels. It also leaves out the black level Plustek's driver
adds after its dark lines (about 1100 counts in the pictures, uneven across
the film); that part has not been run yet. `scan --vendor-levels` calibrates
as the vendor does.

`scan` gives every line of the pass twice the exposure of Plustek's pass, with
the arithmetic of Plustek's driver for its multi-exposure mode: 13 to 18 % less
noise in the dense parts of a negative (no change in the thin parts, where the
grain of the film is what shows), and a pass of 7 minutes. This is for
negatives: film that lets through more than about half of the open light is
cut off. `scan --exposure 1` makes the pass in 3.5 minutes with the vendor's
exposure; 3 and 4 have not been run.

`scan --open-light` is for a pass over an empty holder: open light is brought
to three quarters of full scale instead of above it (Plustek's levels cut it
off), which shows the light and every pixel of the sensor as they are. Run
once.

`prescan` is a quick look before the pass that counts: a pass at 300 dpi and
Plustek's exposure (17 s and the way back), the holder left inside, and then
for every frame the thinnest and the densest place and the longest exposure
the film can take before its thinnest place runs out of the converter's range
(`optiscan/meter.py`; `meter <pass.raw>` does the same for a stored pass). The
exposure is the one thing a pass can be given: there is one lamp and one line
period for the three colours, and the gains of the front end do not change the
noise. It also writes `preview.png`, the frames turned positive roughly, to
look at. `scan --after-pass --exposure N` is then the pass itself, started from
the state the prescan leaves; `scan --after-pass --plan <prescan directory>`
scans frame by frame instead, each frame with the exposure of the plan
(`--exposures 3,3,6,3,3,8` to give them by hand): one calibration, then for
every frame a fast move to it, a pass over it alone and the return of the
holder (`optiscan/framescan.py`; not a sequence of Plustek's). On the one strip
measured so far the exposure that cuts nothing off is the same for every
frame, because the deep shadows of every picture are clear film. `prescan`, `scan --after-pass` and the frame-by-frame scan have run on the scanner.

Two trials beyond what Plustek's program does, written from its driver
and its config (`scan --dpi 7200` and `calibrate --sensor-speed 1` have run; the
latter is only a calibration, no scan has followed it):

- `scan --dpi 7200`: twice the lines along the holder (the holder moves half a
  line of the sensor per line, with the motor table of the pass with twice the
  exposure). The pictures average two lines; `pass.raw` is 2.25 GB.
- `calibrate --sensor-speed 1`: the calibration with the register set the
  config holds for a sensor read at 7200 per inch across, which no mode of this
  model uses. Nothing moves; it stores one white line of 10368 pixels, and
  `python3 tools/sensorline.py <white-line.bin>` says whether the sensor gave
  10368 different pixels. Whether this scanner's sensor can is not known.
- `calibrate --channel-exposure 100,50,100`: one more white line with the
  chip's exposure per colour switched on (per cent for red, green, blue), to
  see whether the sensor has a shutter per colour. Nothing moves. If it has,
  the three colours of a negative can each be given the light they can take
  (`meter` and `prescan` print the per cent); the vendor leaves this off.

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
.venv/bin/python -m optiscan init       # start-up registers only, no motion
.venv/bin/python -m optiscan calibrate  # after load: front-end calibration only, nothing moves; no scan can follow it
.venv/bin/python -m optiscan frames local/scans/<time>/pass.raw   # cut a stored pass again, no scanner
.venv/bin/python -m optiscan meter local/scans/<time>/pass.raw    # frames of a stored pass and the exposure they can take, no scanner
.venv/bin/python -m unittest discover -s tests   # needs the editor extra: pip install -e '.[editor]'
```

If a command stops with a message, read it, look at the scanner, and switch the
scanner off and on before trying again.

## Contents

- `optiscan/usbio.py`: USB transport and the motion guard
- `optiscan/init.py`, `optiscan/tables.py`: start-up sequence and register tables
- `optiscan/sequence.py`: what the sequences share: replies checked against the
  recordings, motor start with limits, motor stop
- `optiscan/start.py`, `optiscan/motor_tables.py`: the vendor's cold start with its
  start-up move
- `optiscan/load.py`: the vendor's holder load
- `optiscan/afe.py`: gain and offset codes of the analog front end from measured
  levels
- `optiscan/shading.py`: shading tables from the dark and white lines
- `optiscan/session.py`: every transfer of a vendor scan session after the holder
  load, checked against two traces
- `optiscan/calibrate.py`, `optiscan/scan.py`: that session as sequences that read the
  scanner's answers: calibration, shading, pass, return of the holder
- `optiscan/quit.py`: what the vendor does on quit after a scan (one holder move,
  standby)
- `optiscan/meter.py`: the frames of a prescan measured, and the exposure the
  film can take
- `optiscan/preview.py`: a small positive picture of a prescan
- `optiscan/framescan.py`: a scan frame by frame, each frame with its own
  exposure
- `optiscan/frames.py`, `optiscan/tiff.py`: the windows of the holder cut out of a
  pass and written as 16-bit TIFF
- `optiscan/dng.py`: a frame as a DNG, the scanner's samples with the editor's settings inside
- `optiscan/picture/infrared.py`, `tools/irdust.py`: a mask of dust from an infrared pass (for the 135i; made-up
  data only so far)
- `optiscan/__main__.py`: the commands
- `tests/`: every sequence compared with the vendor traces (`trace_io.py` plays a
  recording back in place of the scanner); guard tests
- `tools/vendor_config.py`: decodes the vendor's per-model config file
- `tools/regdump.py`: compares register dumps written by the vendor driver
- `tools/usbtrace/`: records the USB traffic of Plustek's own application on macOS
- `tools/ghidra/DecompileByName.java`: Ghidra script that writes chosen functions
  of the vendor driver out as C (run with `analyzeHeadless`)
- `tools/tracelog.py`: prints such a recording as scanner operations
- `tools/scandata.py`: turns the image data of a recording into a picture
  (needs numpy and Pillow)
- `tools/positive.py`: turns the stored pass of a colour negative into
  positive pictures: orange mask out, colours balanced, brightness set, 16-bit
  sRGB TIFF and a small preview (needs numpy and Pillow)
- `captures/`: register dumps and USB traces of the vendor application (start with
  and without a holder, two scans, a restart after the holder was pulled out)
- `docs/protocol.md`: what is known about the protocol, with the source of each fact
- `docs/editor.md`: what the parts of the editor do that the page does not say (the live strip, frames put
  upright, export with OptiSave and DNG)
- `docs/plan.md`: what comes next: trials on the scanner, the edits, dust removal, getting ready for publication

## Related work

- [cgillinger/opticfilm135i-linux](https://github.com/cgillinger/opticfilm135i-linux):
  driver for the OpticFilm 135i, same chip family and wire protocol
- [jboneng/pyopticfilm](https://github.com/jboneng/pyopticfilm): PyUSB driver for
  other OpticFilm models

## Licence

MIT, see `LICENSE`. The recordings in `captures/` are logs of what Plustek's
application sent to the author's scanner.
