# Changes

What changed for the people who use the program. The newest version is at the top; the version of a copy is in
Settings › General › About and in `optiscan --version`.

## Unreleased

- The OpticFilm 8300i (`07b3:181f`), through pyopticfilm (`pip install -e ".[opticfilm-8300i]"`): Connect finds it
  when no OpticFilm 135 is there, and **Scan frame** scans the frame where the holder stands and adds it to the
  strip, with multi-exposure, repeated passes and infrared. The frames open in Cut, Edit, Dust and Export. From the
  command line: `optiscan 8300i status` and `optiscan 8300i scan`. Tried against pyopticfilm's simulated scanner
  only: docs/opticfilm-8300i.md. For owners of one: a test of every function with a report, docs/opticfilm-8300i-test.md,
  and a guided collection of data for a driver of our own, docs/opticfilm-8300i-data.md.
- Connect tells the Plustek scanners apart by their USB ids before it opens one, and names a scanner it cannot scan
  with. `optiscan detect` lists them.

## 0.1.1 (2026-12-14)

- Experimental builds for Linux (x86_64) and Windows (x64), made on GitHub. They start; nobody has run a scanner
  with them yet. Linux needs a udev rule (`install.sh` writes it), Windows the WinUSB driver (Zadig):
  docs/linux-windows.md.
- The dialogs to choose a folder, Show in the file manager, the log and the settings work on all three systems.
- Help › Open Source Licences lists what each build carries.

## 0.1.0 (2026-12-13)

The first release of the Mac application.

- The scanner without Plustek's software: connect, a preview of the strip in about 24 seconds, scans frame by frame
  at 1800, 3600 or 7200 dpi with an exposure of its own for every frame, extra passes over a frame joined into one
  with less noise (OptiScan), eject.
- The holder moves back and forth: a scan starts from wherever the holder stands, and a single frame can be scanned
  again without the whole strip.
- Both rows of the sensor are read, which Plustek's program never does.
- Four windows after the scan: Cut (where the frames are), Edit (colour by choosing among variants, tone, detail),
  Dust (marked by hand, repaired), Export (TIFF, DNG, JPEG).
- Colour negative, black and white and slide film.
- Help › Check for Updates and Help › Report a Problem; a log in `~/Library/Logs/OptiScan 135`.
- Help › Open Source Licences: the licences of everything the application carries (THIRD_PARTY_NOTICES.md).
- Install with Homebrew: `brew install --cask sasha-nordiclab/optiscan/optiscan-135`.

Known limits: the OpticFilm 135 only (the 135i is recognised and refused), Apple silicon, macOS 14 or newer; the
application is not signed with an Apple Developer ID.
