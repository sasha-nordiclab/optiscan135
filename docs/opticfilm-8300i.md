# The OpticFilm 8300i

OptiScan can scan with a Plustek OpticFilm 8300i (USB `07b3:181f`; pyopticfilm lists it as the 8300i SE) and hand
its frames to the editor: Cut, Edit, Dust and Export work on them as they do on a strip from the OpticFilm 135.

The scanning itself is done by [pyopticfilm](https://github.com/jboneng/pyopticfilm), an open driver for Plustek's
manual-feed film scanners. Its authors wrote it from USB recordings of SilverFast and list the 8300i SE as tested on
the scanner. OptiScan's own driver is never used with an 8300i, not even the read-only `status`.

## Why not OptiScan's own driver

The 8300i is a different machine from the 135. On the 135 a motor draws the film holder past a fixed sensor; on the
8300i you push the holder from frame to frame by hand and a carriage moves inside. pyopticfilm reports a GL128
controller on the 8300i; it has its own motor tables, sensor timing and calibration. Everything in `optiscan/` that
moves a motor or writes a register was copied from what Plustek's driver sends to a 135 (docs/protocol.md). Sent to
an 8300i, it could run the carriage into the end of its travel. pyopticfilm already does what the 8300i needs, so
OptiScan uses it for the scanning and keeps its own driver for the 135.

## What you need

- A Mac. OptiScan is made on macOS, and there the scanner needs no driver swap. Quit SilverFast (or VueScan) before
  you connect: only one program can use the scanner at a time.
- Python 3.11 or newer and a checkout of this repository. The Mac application from the release page does not
  include pyopticfilm.
- pyopticfilm and a libusb it can find. `libusb-package` brings its own; Homebrew's libusb works for OptiScan but
  pyopticfilm may not find it on Apple silicon.

```bash
git clone https://github.com/sasha-nordiclab/optiscan135 && cd optiscan135
python3 -m venv .venv
.venv/bin/pip install -e ".[editor,picture,opticfilm-8300i]"   # the editor, pyopticfilm and libusb-package
.venv/bin/python -m optiscan 8300i status                    # warms the scanner up and prints its state
.venv/bin/python app/server.py                               # then open http://127.0.0.1:8135/ in a browser
```

On Windows, libusb only reaches the scanner after its driver has been swapped for WinUSB with Zadig
([docs/linux-windows.md](linux-windows.md), with `07B3 181F` as the device). SilverFast then no longer sees the
scanner until the Plustek driver is put back. On Linux the udev rule in `packaging/linux/60-optiscan.rules` covers
the 8300i.

## In the editor

1. Switch the scanner on and press **Connect**. OptiScan looks for an OpticFilm 135 first; when it finds an 8300i
   instead, pyopticfilm opens it and warms it up: the carriage goes home and the lamp comes on. The Scan panel then
   shows **Scan frame** in place of Preview and the frame list, and Eject is gone because the holder is moved by
   hand.
2. Push the holder in to the first frame and press **Scan frame**. pyopticfilm calibrates, scans the frame and
   brings the carriage home. The frame opens in every window.
3. Push the holder to the next frame and press **Scan frame** again. Each frame is added to the same strip, so the
   editor measures the colour of the film over all of them, as it does with a strip from the 135.
4. **New strip** before the next film starts a new folder.

The settings of Scan frame:

| Setting | What it does |
|---|---|
| Resolution | 7200, 3600 (the usual scan), 2400, 1800 or 1200 dpi. A strip keeps one resolution; another resolution starts a new strip. |
| Exposure | **Single**: one pass. **Multi-exposure**: a short and a long pass merged, the long one metered on the frame. **Multi-exposure 4x**: the long pass four times the short one, as SilverFast does. |
| Passes | 1 to 4 repeats of each pass, aligned and averaged by pyopticfilm, for less noise in the dense parts of a negative. |
| Infrared | An infrared pass after the colour, kept beside the scan as `infrared.raw` for dust work. With 1 pass only: pyopticfilm does not repeat the infrared pass. On silver black-and-white film the infrared shows the picture, not the dust. |

Emulsion and Film in Settings work as they do for the 135. The frames start the right way round, as SilverFast shows
them. If text in a picture reads backwards, change Emulsion.

Stop during a scan cancels it, and nothing is added to the strip. When the program closes (Ctrl-C in its Terminal
window), the lamp goes off and the scanner is free for SilverFast again.

After an error of the scanner nothing more is scanned until Connect has started it anew. With both scanners on USB
Connect goes to the OpticFilm 135. `optiscan detect` lists what is on USB and what OptiScan does with each scanner; it
reads the ids on the bus and opens nothing.

What does not apply to the 8300i: the 135's both-rows sensor reading, its longer exposures and OptiScan passes, the
Calibration tab (pyopticfilm calibrates the 8300i on every scan), Eject, and the scanner's own buttons.

## From the command line

```bash
.venv/bin/python -m optiscan 8300i status
.venv/bin/python -m optiscan 8300i scan --dpi 3600 --exposure adaptive --frames 6
.venv/bin/python -m optiscan 8300i scan --dpi 3600 --infrared --tiff --out local/scans/my-film
.venv/bin/python app/server.py local/scans/my-film
```

`scan` waits for Enter before each frame after the first, while you push the holder on. `--out` names the strip
folder; a strip of the 8300i already there at the same resolution is added to. `--tiff` also writes each frame as a
linear 16-bit TIFF exactly as pyopticfilm gives it (`frame-N.tif`), for Negative Lab Pro or other programs.

Without a scanner, `app/server.py --simulate-8300i` uses pyopticfilm's simulated 8300i SE. Its pictures are made up.
The simulator in pyopticfilm 1.3.12 from PyPI fails its own calibration ("white mean 4329 < 20000"); the sources on
GitHub (tried: commit bfa41a7, which still calls itself 1.3.12) work. This is about the simulator only.

## How a frame is stored

`optiscan/of8300i.py` writes the frames of a strip so that the editor reads them as it reads a pass of the 135:

- `pass.raw`: the frames one after another along the lines, with a short gap of nothing between them. pyopticfilm
  gives rows (the carriage's travel, the short side of the frame) of columns (the sensor, the long side), colours
  aligned and the sensor's shading applied. Rows become lines and columns become pixels. The colour lag that the
  editor removes from a pass of the 135 (`frames.SHIFT`) is added first, so that the editor's removal leaves the frame
  as pyopticfilm gave it. Below 3600 dpi each pixel is written 3600 / dpi times, because the editor averages that
  many back into one. At 7200 dpi lines are at least 10368 pixels wide, which is how the editor knows a line holds
  7200 pixels per inch.
- `pass.json`: `"source": "pyopticfilm"`, the scanner, the resolution, the width of a line and every frame's window
  with its settings. The editor takes the windows and the resolution from here instead of looking for the 135's
  holder. Its streak finder and the 135's calibration are not applied: they belong to the 135's sensor.
- `edit.json` starts each frame turned a quarter, and `scan.json` records the strip as mirrored, so the frame shows
  the way pyopticfilm gives it.
- `infrared.raw`: one linear 16-bit value per pixel, with the same lines and width as `pass.raw`. Each frame's
  infrared lies on the lines of its window, zeros elsewhere. This is the layout `optiscan/picture/infrared.py` reads.

`tests/test_of8300i.py` checks that every frame comes back through the editor's own functions (`negative.window`,
`develop.orient`) exactly as it went in, at every resolution offered.

## State

- Tried against pyopticfilm's simulated 8300i SE and made-up frames. The author of the first version wrote that they ran
  it on their 8300i SE; there is no recorded run on a real one yet. The owner's test
  ([opticfilm-8300i-test.md](opticfilm-8300i-test.md)) makes one, with a report.
- A driver of OptiScan's own for it would need recordings and measurements from a real one: an owner can collect them
  with one command, [opticfilm-8300i-data.md](opticfilm-8300i-data.md).
- Only the 8300i is handled. pyopticfilm also drives the 8200i SE and 8100 (V2), which work the same way and would
  need little more than their USB ids here, but nobody has tried them with OptiScan.
- pyopticfilm is under the GPL-3.0-or-later and OptiScan under the MIT licence. pyopticfilm is installed next to
  OptiScan and only loaded when an 8300i is used. A build of the application that bundled pyopticfilm would have to
  follow the GPL.
