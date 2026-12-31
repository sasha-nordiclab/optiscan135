# NordicLab OptiScan 135

An open-source driver and scanning program for the **Plustek OpticFilm 135** film scanner on macOS.
It replaces Plustek's QuickScan Plus: it talks to the scanner itself, scans smarter than the stock
software does, and takes a strip of film from the holder to finished pictures in one window.

[![Release](https://img.shields.io/github/v/release/sasha-nordiclab/optiscan135)](https://github.com/sasha-nordiclab/optiscan135/releases/latest)
[![Tests](https://github.com/sasha-nordiclab/optiscan135/actions/workflows/tests.yml/badge.svg)](https://github.com/sasha-nordiclab/optiscan135/actions/workflows/tests.yml)
[![Licence: MIT](https://img.shields.io/badge/licence-MIT-blue)](LICENSE)
[![Support on Ko-fi](https://img.shields.io/badge/support-Ko--fi-ff5e5b)](https://ko-fi.com/nordiclab)

<p align="center">
  <img src="docs/images/frame-bakery.jpg" width="420" alt="A frame of Kodak Gold 200 scanned and developed with OptiScan">
</p>
<p align="center"><sub>Kodak Gold 200, scanned on an OpticFilm 135 at 3600 dpi and developed with OptiScan.</sub></p>

> **Community funded.** OptiScan is free and open source. It is made by NordicLab and paid for by the
> people who use it: there is no company behind it and nothing is sold. If it is useful to you,
> [support it on Ko-fi](https://ko-fi.com/nordiclab). That is what pays for the film, the lab scans it is
> compared with and the time.

## Install

With [Homebrew](https://brew.sh):

```bash
brew install --cask sasha-nordiclab/optiscan/optiscan-135
```

Or download `OptiScan-135-…-arm64.dmg` from the
[latest release](https://github.com/sasha-nordiclab/optiscan135/releases/latest), open it and drag
**OptiScan 135** onto Applications. The application is not signed with an Apple Developer ID, so a copy
downloaded by hand has to be let through once:

```bash
xattr -dr com.apple.quarantine "/Applications/OptiScan 135.app"
```

It needs macOS 14 or newer and is made for Macs with Apple silicon. For a Mac with an Intel processor there is
`OptiScan-135-…-x86_64.dmg` on the same page (not through Homebrew); it has not run on a real Intel Mac yet. **Linux and Windows builds** are on the release page
too; they start, but nobody has run a scanner with them yet, and they need one step of setup each (a udev rule on
Linux, the WinUSB driver on Windows): [docs/linux-windows.md](docs/linux-windows.md). If you try one, please say how
it went in the issues. Plustek's software does not have to be
installed; if it is, quit QuickScan Plus before you connect, because only one program can talk to the
scanner.

To update: `brew upgrade --cask optiscan-135`. The program looks for a newer release on GitHub when it
starts and says so in its top bar (this can be switched off in Settings › General; nothing about you or
your scans is sent).

## How a strip is scanned

<img src="docs/images/app-scan.jpg" align="right" width="230" alt="The Scan panel: connect, settings, preview, scan quality and the list of frames">

**1. A preview in 24 seconds.** The holder is drawn in and the whole strip is read at 300 dpi. The
program finds the frames and works out an exposure for each of them.

![The preview of a strip of six frames](docs/images/strip.jpg)

**2. Frame by frame.** All six frames or only the ones you tick, each with its own exposure. Not happy
with one? Scan just that frame again: about two minutes instead of the whole strip.

**3. The holder moves back and forth.** Plustek's driver runs the whole strip one way and drives home.
OptiScan scans from wherever the holder stands, forward or backward, with no empty trips.

**4. More light where the film is dense.** With OptiScan ticked, a frame gets three passes (forward,
back and forward again), each with a longer exposure, and they are joined into one frame with less
noise.

<br clear="right">

## What the driver does that the stock one does not

- **Both rows of the sensor.** The scanner's sensor has two rows of pixels, half a pixel apart.
  Plustek's driver reads one. OptiScan reads both: twice the light for every pixel at 3600 dpi, or
  10368 pixels across the film in the Ultra 7200 mode.
- **Longer exposures.** A line can be exposed up to eight times longer than the stock driver does.
  Noise in this scanner is cured by light and by nothing else, so this is where the cleaner shadows
  come from.
- **A calibration that does not clip.** The white level is set below the top of the scale. In the stock
  program's file of the same film 4.7 % of the red pixels were cut off at the maximum; here none are.
- **A quieter, steadier transport.** The motor runs in eighth steps instead of half steps. Lines waver
  0.2 pixels along the holder instead of 1.1.
- **Each colour on its own.** Red, green and blue can each get their own exposure, to pull more out of
  the dense parts of a negative.

These numbers are from one scanner and one strip of film; the measurements and how they were made are
in [docs/protocol.md](docs/protocol.md).

## From the negative to the picture

<p align="center">
  <img src="docs/images/app-edit.jpg" width="760" alt="The Edit window: the frame in the middle and six colour variants around it">
</p>

After the scan the program has four more windows:

- **Cut**: where the frames lie on the strip and which way up they are.
- **Edit**: colour the darkroom way. Your frame is in the middle with six colour steps around it; pick
  the one that looks right, and again, until it is. Then tone and detail. The colour of a negative
  starts from the film's own grey, measured over the whole strip.
- **Dust**: mark dust and scratches with a brush and have them repaired.
- **Export**: 16-bit TIFF, DNG (the scanner's own samples with your settings inside, or the
  finished picture), JPEG, or TIFF Pack: the finished picture and the untouched scan in one file,
  which OptiScan opens again.

Colour negative, black and white and slide film.

## The same negative, five ways

One frame of Kodak Gold 200. OptiScan's version has a small colour correction made in the editor; the
others are as they came.

| OptiScan 135 | Camera + macro lens | Frontier SP500 | Noritsu HS-1800 | QuickScan Plus + Negative Lab Pro |
|:---:|:---:|:---:|:---:|:---:|
| ![OptiScan](docs/images/compare-optiscan.jpg) | ![Camera scan](docs/images/compare-camera.jpg) | ![Frontier SP500](docs/images/compare-frontier.jpg) | ![Noritsu HS-1800](docs/images/compare-noritsu.jpg) | ![QuickScan Plus with Negative Lab Pro](docs/images/compare-quickscan-nlp.jpg) |

The same frame at 100 %, 3600 dpi:

<p align="center">
  <img src="docs/images/crop-100.jpg" width="540" alt="A crop of the frame at 100 %">
</p>

What it does not do: the lens of this scanner resolves about 4500 dpi, so 7200 gives less noise, not
more detail, and a Frontier still holds finer detail. Colour noise is higher than in the lab scans.

## How long it takes

| | |
|---|---|
| Connect | 4 s |
| Preview of the strip | 24 s |
| One frame at 3600 dpi, stock exposure | 31 s |
| One frame at 3600 dpi, exposure 4.5 | 2 min 20 s |
| Six frames at 3600 dpi in one go | 9 to 10 min |
| One frame at 3600 dpi with OptiScan (three passes) | 12 min 34 s |
| One frame at Ultra 7200 with OptiScan | 25 min |

At the stock exposure the driver is as fast as Plustek's program; every step of exposure adds about
half a minute to a frame.

## State of the project

This is young software that runs a scanner's motor without the maker's program. It has been used on
the author's OpticFilm 135 and, as an experiment, on a few owners' scanners. A fault could leave the holder stuck or strain the transport: **use it at
your own risk.** The project is not affiliated with Plustek.

- Works: the OpticFilm 135 (USB `07b3:1422`) with the film strip holder.
- Not tested: the slide holder.
- Experimental, from 0.2.0 on: the **OpticFilm 135i** (`07b3:1436`) and the **OpticFilm 8200i**, SE and Ai
  (`07b3:1825`). The author has neither: the commands were written from owners' recordings and have run on two
  135i and two 8200i. Stay beside the scanner, and tell us how it went.
- Experimental, from 0.3.5 on: the **OpticFilm 8300i** (`07b3:181f`). Scans at 1200 and 3600 dpi and in
  infrared have run on one owner's 8300i SE through the Scanner Tester (release `tester-latest`, sources in
  [tools/tester](tools/tester)); the application itself has not met one yet, and 7200 dpi has not been tried.
- macOS is where it is made and used. Linux and Windows builds are made automatically and start. On
  Windows one owner has scanned with a 135i, from the sources; the builds themselves have not met a scanner yet ([docs/linux-windows.md](docs/linux-windows.md)).

If the holder ever gets stuck: switch the scanner off, wait 30 seconds, switch it on and press Eject.
Is it still inside? On a 135 do the whole round once more; on a 135i press Eject again, it comes out an inch at a time. On an 8200i or
8300i the holder has no motor: pull it out by hand.

## When something goes wrong

**Help › Report a Problem…** in the application writes a zip with the program's log, its version and
the scanner's last state (no pictures; paths are written from `~`), shows it in the Finder and opens
the form for a [new issue](https://github.com/sasha-nordiclab/optiscan135/issues/new/choose). Attach
the zip and say what you did and what happened. The program never sends anything by itself.
If something is awkward rather than broken, switch on the journal of your actions in Settings › General first: it stays on your
computer, and the report offers to put it into the zip.

Wishes and ideas go to the [issues](https://github.com/sasha-nordiclab/optiscan135/issues) too.
What changed in each version: [CHANGELOG.md](CHANGELOG.md).

## Support the project

OptiScan is open source under the MIT licence: the driver, the editor and the notes on how the scanner
talks over USB. It exists because the NordicLab community pays for it, and it needs that support to go
on: a 135i and an 8200i, other scanners, and Linux and Windows tried with a real scanner.

- **[Ko-fi: ko-fi.com/nordiclab](https://ko-fi.com/nordiclab)**
- [YouTube: @nordiclab](https://www.youtube.com/@nordiclab)
- [Instagram: @sasha_nordiclab](https://www.instagram.com/sasha_nordiclab/)
- [nordiclab.org](https://nordiclab.org)

Telling other people with this scanner about it helps as much.

## For developers

**[docs/README.md](docs/README.md) says what to read for what.** The code is in folders, each with a README that names every
file in it:

| Folder | What is in it |
|---|---|
| [optiscan/](optiscan/README.md) | the driver, the `optiscan` command, the picture maths |
| [optiscan/plustek/](optiscan/plustek/README.md) | what talks to Plustek's scanners: the chip, the sequences, the models |
| [optiscan/sp500/](optiscan/sp500/README.md) | the Fujifilm Frontier SP-500, being written |
| [app/](app/README.md) | the editor: a local server and the page it shows |
| [tests/](tests/README.md) | the tests; no scanner is needed |
| [tools/](tools/README.md) | programs run by hand: reading passes, trials, the vendor's program, the tester for owners |
| [packaging/](packaging/README.md) | the application's window and its builds |
| [captures/](captures/README.md), [recordings/](recordings/README.md) | recorded USB traffic the driver is checked against |

The three pages to begin with: [how the parts fit together](docs/architecture.md), [recipes](docs/how-to.md) and
[what the words mean](docs/glossary.md). How the scanner works, with the source of every fact, is in the
[protocol notes](docs/protocol.md); the rules for anything that moves the motor are in [CONTRIBUTING.md](CONTRIBUTING.md).

Python 3.11 or newer; libusb from Homebrew on a Mac ([on Linux](docs/linux-windows.md#from-the-sources-on-linux)):

```bash
git clone https://github.com/sasha-nordiclab/optiscan135 && cd optiscan135
python3 -m venv .venv && .venv/bin/pip install -e ".[editor,picture]"
brew install libusb
.venv/bin/python -m optiscan status          # read-only, safe at any time
.venv/bin/python tests/run.py
```

## Related work

- [cgillinger/opticfilm135i-linux](https://github.com/cgillinger/opticfilm135i-linux):
  driver for the OpticFilm 135i, same chip family and wire protocol
- [jboneng/pyopticfilm](https://github.com/jboneng/pyopticfilm): PyUSB driver for
  other OpticFilm models

## Licence

OptiScan is under the MIT licence, see [LICENSE](LICENSE). The application also carries Python, libusb, NumPy,
Pillow, ONNX Runtime, pywebview, PyObjC and two models (LaMa for the dust repair, an orientation model to turn frames
upright), each under its own licence: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md), and the full texts in the
application under Help › Open Source Licences.

Plustek and OpticFilm are trademarks of Plustek Inc.; Frontier, Noritsu, Kodak and Negative Lab Pro belong to their
owners. They are named only to say what this works with and what it is compared with; OptiScan is not affiliated with
any of them. The recordings in `captures/` are logs of what Plustek's application sent to the author's scanner; no
part of Plustek's software is in this repository.
