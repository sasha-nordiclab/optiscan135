# Helping with OptiScan

## Saying that something went wrong

In the application, **Help › Report a Problem…** writes a zip (the log, the version, the scanner's last state; no
pictures, and paths are written from `~`), shows it in the Finder and opens the form for a new issue. Attach the
zip, say what you did and what happened. Nothing is ever sent by the program itself.

From a checkout the log is what the terminal shows; `optiscan status` prints the scanner's state and is always safe
to run (it only reads).

If the holder is stuck: switch the scanner off, wait 30 seconds, switch it on and press Eject (or `optiscan eject`).
Is it still inside? On a 135 do the whole round once more; on a 135i press Eject again, it comes out an inch at a time. On an 8200i or
8300i the holder has no motor: pull it out by hand.

## Owning a 135i

Nobody who writes the driver has a 135i: its sequences are written from owners' recordings and tried step by step
on owners' scanners. If you have one, the Scanner Tester (the `tester-latest` release, sources in `tools/tester/`)
runs those steps one at a time and packs what it saw.

## Changing the code

[docs/README.md](docs/README.md) says what to read for what; [docs/how-to.md](docs/how-to.md) has the common changes step by step. Python 3.11 or newer:

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[editor,picture]"
.venv/bin/python tests/run.py                         # every test, in several processes: about three minutes; no scanner needed
.venv/bin/python tests/run.py test_page.py            # one file
.venv/bin/python app/server.py --port 8137 --simulate <pass.raw> --simulate-preview <preview.raw> --scans <folder>   # the editor without a scanner
```

How to make the two files of the last command: [docs/how-to.md](docs/how-to.md#run-the-editor-without-a-scanner).

- The tests play recordings of scanners (`captures/`, `recordings/`) in place of the scanner. A change to what is sent to the
  scanner needs a test against a recording, and says in `docs/protocol.md` what it is based on and whether it has
  run on a real scanner.
- Anything that moves the motor or writes registers is first read in Plustek's own driver, not carried over from
  drivers of related chips. `docs/protocol.md` is the place to read before changing a sequence.
- A new file gets a line at its top on what it is for, and a line in the README of its folder. A file goes where its
  neighbours do the same kind of thing; imports name the folder (`from optiscan.film import frames`), those of the same
  folder start with a dot inside `optiscan/`.
- A class with tests is not inherited by another file: its tests would run twice. What several files need goes into a
  class without tests (`Frames` in `tests/editor/test_scanner.py`).
- `tests/page/test_page.py` describes the layout of the editor's page; a change of the page changes its tests.
- Code, comments and documents are in plain English. One pull request, one thing.

## Releases

`optiscan/__init__.py` holds the version and `CHANGELOG.md` a section for it. `packaging/macos/release.sh` builds
the application, puts it into a disk image and writes the Homebrew cask; it prints the commands that publish. The application asks
GitHub for the newest release at start (unless switched off in the settings) and says when there is one.
