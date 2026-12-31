# `optiscan`: the driver

The Python package behind the application. It talks to the scanner over USB (pyusb over libusb), finds the frames in
the lines it reads, and holds the picture maths of the editor. The command line is `python -m optiscan`
([the driver and its command line](../docs/driver.md)); the editor in [`app/`](../app/README.md) imports the same
package. The words of the trade (pass, shading table, AFE and so on) are in the [glossary](../docs/glossary.md).

## Folders, and which uses which

| Folder | What is in it |
|---|---|
| `core/` | files, picture formats, the log of a run, finding libusb. No scanner's sequences or geometry. |
| `film/` | where the frames lie in a pass, what exposure the film can take, a rough preview. Sends nothing. |
| `picture/` | picture maths on stored lines and densities. Sends nothing. |
| `plustek/` | the Plustek scanners: everything that is sent to them. See [its README](plustek/README.md). |
| `sp500/` | the Fujifilm Frontier SP-500, a scanner of another kind, with a command of its own. See [its README](sp500/README.md). |
| `__main__.py` | the command line: reads the arguments, calls the above, prints. |

```mermaid
flowchart TD
    main["__main__.py"] --> plustek
    main --> film
    main --> picture
    main --> core
    plustek --> film
    plustek --> picture
    plustek --> core
    film -->|"sizes, levels"| plustek
    film --> core
    picture --> film
    picture -->|"sizes, levels"| plustek
    picture --> core
    sp500 --> picture
    sp500 --> core
```

- `core/` imports nothing else of the package but its version number.
- `film/` and `picture/` send nothing, but they are not free of `plustek/`: they take line widths, levels and model
  numbers from `plustek/models.py`, `plustek/chip/` and `plustek/sequences/scan.py`. Some of those import pyusb.
- `picture/` uses `film/`; `film/` does not use `picture/`.
- `plustek/` uses `picture/` to finish the files of a scan (bring the two sensor rows together, lay the infrared picture
  beside the colour one) and `film/` for the places of the frames and the exposure to advise.
- pyusb is the only package that is always needed. Nearly all of `picture/`, `film/framefind.py` and `core/stored.py`
  need numpy, and the command line imports them only where it uses them: for `prescan`, `meter` and the default `scan`
  of a 135 (both sensor rows), not for `scan --sensor-speed 2`. The editor's drivers, `driver135i.py` and
  `editor8200i.py`, need numpy to be imported.

## Files

| File | What it does and who uses it |
|---|---|
| `__main__.py` | The command line, `python -m optiscan <command>`; `--help` lists the commands. It prints what `plustek/` returns. |

### `core/`

| File | What it does and who uses it |
|---|---|
| `atomic.py` | Writes a file whole or not at all, through a temporary file and a rename. Used by the editor, the drivers and the picture files. |
| `behind.py` | A thread that writes and logs the lines of a pass while the next ones are read, so a slow disk does not stall the USB. Used by `plustek/driver.py`. |
| `dng.py` | Writes a frame as a DNG, the scan as it is or the finished picture with a profile that Lightroom shows it by, with the settings as notes inside. Used by the editor's export. |
| `libusb.py` | Finds libusb 1.0 wherever the computer keeps it and gives pyusb its backend. |
| `runlog.py` | Logs the USB transfers of a step in the format of the [usbtrace recordings](../tools/usbtrace/README.md). Used for the 135i, 8200i and 8300i, not for the 135. |
| `stored.py` | Reads the raw files of a scan so that a file taken away by the system (iCloud) is an error, not a crash. |
| `tiff.py` | Writes uncompressed 16-bit RGB TIFF row by row. Used by frame cutting, export and tools. |
| `tiffpack.py` | Writes and reads a TIFF Pack: one TIFF with the finished picture first and other images and notes inside, deflated. Used by `app/scans/pack.py`. |

### `film/`

| File | What it does and who uses it |
|---|---|
| `framefind.py` | Finds the holder and the frames by the picture: how many there are and where they lie. Used by the editor and scan plans. |
| `frames.py` | The layout of a pass, its six strip-holder windows, and the cutting of frames into TIFF files (`optiscan frames`). |
| `meter.py` | Measures the frames of a stored pass and says the longest exposure the film can take (`prescan`, `meter`, the editor). |
| `preview.py` | Writes `preview.png`, a rough positive of the frames side by side. Used by `prescan` and `meter --out`. |

### `picture/`

| File | What it does and who uses it |
|---|---|
| `chain.py` | The editor's picture maths in numpy: the reference for the shader `app/static/edit/gl.js`. |
| `colour.py` | ICC profiles and the conversion to ProPhoto RGB or Display P3. Used by the editor and `develop.py`. |
| `crop.py` | Narrows a holder window to the picture inside it, leaving out the clear film around. Used by the editor. |
| `defects.py` | Finds bad sensor pixels from the dark and white lines of a pass and stores them. Used by the editor. |
| `detail.py` | Microcontrast, sharpening and grain on a developed picture. Used by the editor. |
| `develop.py` | Measures the numbers of a strip and develops frames with them; writes TIFF and JPEG. Used by the editor. |
| `fill.py` | How much of the converter's range a pass used and whether it clipped. Shown in the editor as Scan quality; also used by `editor8200i.py`. |
| `honeycomb.py` | The picture of a Frontier SP-500 from the shots of its sensor, and the light for a scan from the preview. Used by `sp500/`. |
| `infrared.py` | Holds the `infrared.raw` format and turns an infrared pass into a mask of dust and scratches. |
| `lights.py` | Highlights and Shadows: how light it is round every place of a frame, for printing the light or the dark places for themselves. Used by the editor. |
| `merge.py` | Joins several passes of the same film, at different exposures, into one. Used by the editor; also runs on its own. |
| `negative.py` | Colour negative to positive: film base, density, balance. Used by the editor and `tools/passes/positive.py`. |
| `noise.py` | Signal to noise of a frame, from the samples of its pass. Used by the editor. |
| `place.py` | Puts one pass on another to a fraction of a line and of a pixel, with its tilt. Used by `merge.py`. |
| `sharpness.py` | How sharp a scanned frame is, judged from its own detail. Used by the editor. |
| `shifts.py` | Finds how far one pass lies from another, in lines and pixels. Used by `merge.py`, `place.py` and `tools/trials/backtest.py`. |
| `stripes.py` | Finds and removes streaks along the holder made by single sensor pixels. Used by the editor and `negative.py`. |
| `threads.py` | One shared pool of threads for numpy work done in parts. |
| `wide.py` | Makes `pass.raw` from `sensor.raw` (both sensor rows): flat field and row alignment. Used by the driver and the editor. |

## A scanner of another maker

It goes in a folder of its own beside `plustek/`, with its own transport on `core/libusb.py`, as [`sp500/`](sp500/README.md)
does; `core/atomic.py` and `core/behind.py` can serve it as they are. What assumes Plustek today:

- `film/` and `picture/` import their line widths and levels from `plustek/`;
- `core/runlog.py` writes a register read in the form of the GL126 chip's request, and `core/tiff.py` and
  `core/dng.py` name Plustek as the maker of the scanner;
- the editor calls `plustek/driver.py` and imports the models, `chip/session.py` and the sequences in many places.

## Imports

- A file in the same folder is imported with a dot (`from .threads import in_order`).
- A file in another folder is imported by its full name (`from optiscan.core import atomic`). `__main__.py`,
  `plustek/driver.py` and `plustek/models.py` also reach into the folders below them with a dot.
- A folder's `__init__.py` holds a docstring only. The package's own `__init__.py` also holds `__version__`.
