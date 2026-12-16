# Testing an OpticFilm 8300i

For the owner of an OpticFilm 8300i: one command that tries every function of OptiScan on your scanner and writes a
report. It takes about 15 minutes. Most of it runs by itself; you put film in, push the holder on once and answer a few
questions.

## Before you start

- A Mac or a Linux computer with Python 3.11 or newer, 5 GB free, and OptiScan's sources with the 8300i in them.
- A strip of colour negative film with at least two pictures. Best is one with a sign or text in it, so that a mirrored
  picture shows.
- Quit SilverFast, VueScan and QuickScan Plus.

```bash
python3 -m venv .venv
```

```bash
.venv/bin/pip install -e ".[editor,picture,opticfilm-8300i]"
```

Is the scanner seen? This opens nothing and moves nothing:

```bash
.venv/bin/python -m optiscan detect
```

It should say `OpticFilm 8300i (07b3:181f): scanned through pyopticfilm`.

## The test

```bash
.venv/bin/python tools/live8300i.py
```

Stay near the scanner. **If it grinds or knocks, switch it off.** After the first scan you are asked how it sounded;
answer `n` and nothing moves any more. The same happens by itself after the first error the scanner gives.

| Step | What must hold |
|---|---|
| Before the start | the scanner found, no other scanning program open, room on the disk |
| Connect | the carriage home, the lamp on |
| The buttons of the 135 are refused | Eject, Preview, Calibrate and settings that do not exist are refused |
| Scan frame, 1200 dpi | light in every colour, not cut off, a picture in it; the editor opens it |
| The same frame again | it lies within 6 pixels of the first and is within 10 % as bright |
| Stop in the middle of a scan | nothing added to the strip, the carriage home |
| A scan after Stop | the same frame, as before the stop |
| Multi-exposure, 4x, 2 passes | as for a scan; the noise is measured beside that of one pass |
| Infrared | an infrared plane with light and a picture in it |
| New strip | the next frame goes into a folder of its own |
| The next frame of the strip | *you push the holder on*; another picture, in the same strip |
| Export | TIFF, JPEG and DNG are written, read back, and lie landscape |
| Scan frame, 3600 dpi | as at 1200; with `--full` also 1800, 2400 and 7200 (half an hour more, 15 GB) |
| Your eyes | not mirrored, the colours of the scene, the whole frame, no colour fringes, the right buttons |
| The program closed and started again | the lamp off; Connect finds the scanner again |

It works through the editor's own server, with the requests the page's buttons send, so what passes here works in the
window too. How the page itself looks is what your own answers are for.

## The report

At the end the test names a file `optiscan-8300i-<date>.zip` in your home folder. Attach it to the issue. It holds
`report.md` (the table with the numbers), `report.json`, the program's log, and a small picture of every scan. Look
into it first: the pictures are yours. `--no-pictures` leaves them out. The test sends nothing anywhere, cuts your home
folder's name out of the texts and reads no serial number.

The full scans stay in the folder beside the zip and can be deleted.

## Without a scanner

`tools/live8300i.py --simulate --yes` runs the steps on pyopticfilm's simulated scanner, for work on the test itself.
It needs pyopticfilm from GitHub ([why](opticfilm-8300i.md#from-the-command-line)).
