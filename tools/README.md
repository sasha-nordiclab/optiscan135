# Tools

Programs run by hand. None is part of the application. The editor and the `optiscan` command import nothing from
here. `tester/` and `practice/` are programs of their own that use the project's code.

Run them from the root of the repository. The packages come from `pip install -e ".[editor]"` (numpy, Pillow, scipy);
`python3` below is the Python that has them. Words of the trade (pass, frame, AFE):
[docs/glossary.md](../docs/glossary.md).

In `passes/`, `trials/`, `vendor/` and `practice/` only `trials/stop_test.py` talks to a scanner, and it moves the
motor. `tester/` can drive a scanner too, see [its README](tester/README.md).

## `passes/`: stored scans

Each reads the files of a scan (`pass.raw` is the raw data of a whole pass) and needs numpy. Files are written beside
what was read; `positive.py`, `cut.py`, `dust.py` and `irdust.py` take `--out DIR`.

| File | Takes and gives | Also needs | Run |
|---|---|---|---|
| `positive.py` | `pass.raw` of a colour negative in, positive TIFFs and a preview JPEG out | Pillow for the preview | `python3 tools/passes/positive.py <pass.raw>` |
| `cut.py` | `strip.tif` (a pass as one picture, from `optiscan scan --strip` or `frames --strip`) in, `frame-N.tif` out | | `python3 tools/passes/cut.py <strip.tif>` |
| `framefind.py` | `pass.raw` files in; prints which holder it shows and where the frames lie | | `python3 tools/passes/framefind.py <pass.raw>` |
| `wide.py` | a scan folder at sensor speed 1 in, joins the two sensor rows into `pass.raw` | | `python3 tools/passes/wide.py <scan folder>` |
| `dust.py` | `pass.raw` of a colour negative (3600 dpi, 5184-pixel lines) in, a dust mask per frame and a sheet of finds out | Pillow, scipy | `python3 tools/passes/dust.py <pass.raw>` |
| `dustmark.py` | meant to write `mask-N.png` from the editor's dust marks; fails on a marked frame (`dust.Marks` has no `mask`) | Pillow | `python3 tools/passes/dustmark.py <scan folder>` |
| `irdust.py` | `pass.raw` and `infrared.raw` in, a dust mask of the whole pass out; prints the number of dust places | Pillow | `python3 tools/passes/irdust.py <scan folder>` |
| `edge.py` | `pass.raw` of a razor blade in the holder in; prints the sharpness (MTF) | | `python3 tools/passes/edge.py <pass.raw>` |
| `stripes.py` | one or more `pass.raw` of 5184-pixel lines in; prints how strong the streaks of single sensor pixels are | | `python3 tools/passes/stripes.py <pass.raw> [...]` |

## `trials/`: results of trial passes

The trials are commands of `optiscan` that send the scanner something the vendor's program does not. The readers here
only read what such a command saved, and need numpy.

| File | Takes and gives | Run |
|---|---|---|
| `sweep.py` | blocks of `optiscan sweep`; prints level, noise and cut-off per gain code and line period | `python3 tools/trials/sweep.py <sweep folder>` |
| `frametest.py` | passes of `optiscan frametest`; prints noise, clipping and level per exposure | `python3 tools/trials/frametest.py <folder>` |
| `response.py` | the same `frametest` folder; prints the sensor's response against counts collected | `python3 tools/trials/response.py <folder>` |
| `backtest.py` | passes of `optiscan backtest`; prints how a backward pass falls on the forward one | `python3 tools/trials/backtest.py <folder>` |
| `speedtest.py` | passes of `optiscan speedtest`; prints what sensor speed 1 adds, saves a report and two PNGs (needs Pillow) | `python3 tools/trials/speedtest.py <folder>` |
| `sensorline.py` | a `white-line.bin` of `optiscan calibrate --sensor-speed 1`; says whether the pixels are different ones | `python3 tools/trials/sensorline.py <white-line.bin>` |
| `stop_test.py` | **moves the motor**: stops it during the start-up move and prints the status register | `python3 tools/trials/stop_test.py [seconds]` |

`stop_test.py` needs a 135 just switched on with a holder in the slot and the vendor's program closed, and the scanner
has to be switched off and on afterwards.

## `vendor/`: Plustek's driver and recordings of it

| File | Takes and gives | Run |
|---|---|---|
| `tracelog.py` | a USB log in; prints it as register writes, reads, bulk transfers; `--bulk-out DIR` saves the data sent (needs `.bulk`) | `python3 tools/vendor/tracelog.py <log>` |
| `scandata.py` | a USB log and its `.bulk` in, a picture of the last scan out; needs numpy and Pillow | `python3 tools/vendor/scandata.py <log> --out out.png` |
| `regdump.py` | register dumps written by Plustek's driver in; prints the registers that differ (`--base`: from the installed driver's table) | `python3 tools/vendor/regdump.py <dump> <dump>` |
| `vendor_config.py` | the model's settings file of an installed Plustek driver in; prints how long its tables are (`--json`: the tables) | `python3 tools/vendor/vendor_config.py [plist]` |

The USB logs: [usbtrace/README.md](usbtrace/README.md) and [captures/README.md](../captures/README.md).
The `.bulk` file beside a log holds the data of the bulk transfers; `captures/` has none.

## `usbtrace/`: recording the vendor's program

`usbtrace.c` and `run-traced.sh` record the USB traffic of QuickScan Plus on macOS. How:
[usbtrace/README.md](usbtrace/README.md).

## `guide/`: the user guide

| File | Takes and gives | Run |
|---|---|---|
| `guide.py` | the tooltips of the pages and scripts in `app/static/` in, [docs/guide.md](../docs/guide.md) out; `--check` fails when the guide is out of date | `python3 tools/guide/guide.py` |

It needs no packages and no scanner. A new part of the page or a new script with tooltips is put into a table at the top of the file.

## `ghidra/`: reading the vendor's driver

| File | Takes and gives | Run |
|---|---|---|
| `DecompileByName.java` | a Ghidra project with Plustek's `ScanApi`; writes the C of every function whose name matches | as a Ghidra `analyzeHeadless` script |

The whole command is in the comment at the top of the file. Its last arguments are an output folder and parts of
function names.

## `tester/`: the Scanner Tester

An application for owners of a Plustek OpticFilm, a PrimeFilm 1800 AFL or a Reflecta RPS 10M who want to help: it records what a scanning
program sends, or runs trials of OptiScan's own driver. Its files and how to build it: [tester/README.md](tester/README.md).

## `practice/`: the editor without a scanner

The application on a simulated, quick scanner, with a journal of what the person does, to try the interface. No USB.

| File | Takes and gives | Run |
|---|---|---|
| `practice.py` | a stored 3600 dpi pass and a 300 dpi pass in; a window (or `--browser`) and a journal in `local/practice/` | `python3 tools/practice/practice.py` |
| `journal.py` | a journal (the newest if none is named) in; prints the actions in order and where the person was held up | `python3 tools/practice/journal.py [journal.jsonl]` |
| `note.js` | the Note button and page errors, added to the page during a practice run only | loaded by `practice.py` |

The default passes of `practice.py` lie in `local/scans/`, which is not in git: name your own with `--pass` and
`--preview`. The window needs pywebview; `--browser` does not.
