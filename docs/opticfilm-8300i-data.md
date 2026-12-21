# Collecting data from an OpticFilm 8300i

For the owner of an OpticFilm 8300i who wants to help OptiScan learn to drive it.

OptiScan's own driver was written for the OpticFilm 135 by recording what goes over USB and measuring what the scanner
can do. The same is now wanted for the 8300i, and nobody who writes OptiScan has one. This page is about one program
that runs on your computer, scans a frame several times with every transfer written down, measures the light and the
noise, and leaves two files for you to send. Nothing is sent by the program itself.

## Is it safe for the scanner?

- Every command goes through [pyopticfilm](https://github.com/jboneng/pyopticfilm), a driver that its authors list as
  tested on this model. Nothing made for the 135 is sent.
- The carriage makes ordinary scans and no other moves. The one part that tries settings of our own, the exposure and
  the gain, runs with the motor switched off.
- After the first error of the scanner, or if you answer that the scan sounded wrong, nothing more is scanned. At most
  the carriage is brought home.
- All the same, this program itself has only run on a simulated scanner so far. You would be the first, and you do it
  at your own risk. **Stay near the scanner, and if it grinds or knocks, switch it off.**

## What you need

- A Mac or a Linux computer with Python 3.11 or newer, git, and 6 GB free.
- A strip of colour negative film whose picture you do not mind sending. Fine detail is good. Do not clean it: the
  dust is wanted for the infrared.
- About half an hour.

On Windows the scanner would first need another USB driver, after which SilverFast no longer finds it. Better use
Windows for [the recording of SilverFast](#a-recording-of-silverfast-windows) below.

## Set up

In a terminal (on a Mac: the program Terminal), one line after another:

```bash
git clone -b opticfilm-8300i-data https://github.com/sasha-nordiclab/optiscan135.git
```

```bash
cd optiscan135
```

```bash
python3 -m venv .venv
```

```bash
.venv/bin/pip install -e ".[editor,picture,opticfilm-8300i]"
```

Linux only, once, so that you may use the scanner without being root; then switch the scanner off and on:

```bash
sudo cp packaging/linux/60-optiscan.rules /etc/udev/rules.d/ && sudo udevadm control --reload
```

Is the scanner seen? This opens nothing and moves nothing:

```bash
.venv/bin/python -m optiscan detect
```

It should say `OpticFilm 8300i (07b3:181f): scanned through pyopticfilm`.

## Run it

```bash
.venv/bin/python tools/collect8300i.py
```

It tells you what to do and waits for Return:

1. Quit SilverFast and other scanning programs. Scanner off, 30 seconds, on. Film in the holder, holder in.
2. Press the buttons on the scanner when you are asked.
3. After the first scan: did it sound normal?
4. Wait through the scans (about 20 minutes, nothing to do).
5. Take the holder out when you are asked: the last scan is of the light alone.
6. Wait three more minutes; the motor is off. If a step there fails, switch the scanner off for 30 seconds and on
   again before anything else: the chip may have stopped answering.

Ctrl-C stops it: a running scan is cancelled, the carriage goes home, and what was collected so far is packed.

With more time and 20 GB free, `--full` adds 1800, 2400 and 7200 dpi and an infrared scan at 7200:

```bash
.venv/bin/python tools/collect8300i.py --full
```

The part with the motor off alone, a few minutes, no film (after it failed in a full run):

```bash
.venv/bin/python tools/collect8300i.py --only standing
```

## Send it

Two files are left in your home folder:

- `optiscan-8300i-data-<date>-report.zip`, a few MB: attach it to
  [the issue about the 8300i](https://github.com/sasha-nordiclab/optiscan135/issues/2).
- `optiscan-8300i-data-<date>-data.zip`, about 1 GB, more with `--full`: too big for GitHub. Put it in any cloud
  folder (Google Drive, Dropbox, iCloud Drive, WeTransfer) and post the link in the issue.

An issue is public, and so is a link posted in it. The files hold your frame, also in the raw data (`--no-pictures`
only leaves out the small previews), the kind of computer and system, and the versions of the programs. The name of
your home folder is cut out. The USB "serial number" of these scanners is the date of their firmware; it is kept only
when it has that form.

## A recording of SilverFast (Windows)

Not needed, but it would tell us how the maker's partner drives the scanner. It is made with Wireshark and the
scanner's ordinary driver.

1. Install [Wireshark](https://www.wireshark.org/) and tick **USBPcap** in its installer. Restart the computer.
2. Start Wireshark. Beside each **USBPcap** interface is a gear: open them until you find the one that lists the film
   scanner. There untick **Capture from all devices connected**, tick the scanner only, and tick **Capture from newly
   connected devices** and **Inject already connected devices descriptors**. Press **Start**.
3. Switch the scanner off and on, start SilverFast and scan one frame. Most wanted, each as a recording of its own:
   3600 dpi with iSRD (the infrared), 7200 dpi with iSRD, 720 dpi, 1440 dpi.
4. Stop the recording after each scan (the red square) and save it with **File › Save As** as `pcapng`.

USBPcap records what it is told to, and that can be your keyboard, with everything you type. **Do not post the
recording as Wireshark saved it.** Copy it to the Mac or Linux computer that is set up as above and let this program
take out every device that is not the scanner:

```bash
.venv/bin/python tools/collect8300i.py --capture scan-3600.pcapng scan-720.pcapng
```

It says how many other devices were taken out and names the file to send.

## Does OptiScan itself work with your 8300i?

That is another test, of 15 minutes, with its own small report: [opticfilm-8300i-test.md](opticfilm-8300i-test.md).

## What is in the files

For whoever works on the driver.

| File | What it holds |
|---|---|
| `report.md`, `report.json` | Every step: result, levels, noise, how far the repeated frame moved, the recording it belongs to |
| `registers-cold.json` | The chip's registers after power-on, before anything was written |
| `NN-name.log`, `NN-name.log.bulk` | Every USB transfer of a step in the format of [tools/usbtrace](../tools/usbtrace/README.md); the sensor's data, untouched, in `.bulk` |
| `standing.json` | Motor off: level, noise from line to line and share at full scale for each light, exposure and gain; 64 lines each, in the `standing-lamp`, `standing-dark` and `standing-infrared` recordings |
| `pyopticfilm.log`, `calibration.json` | What pyopticfilm said and what it calibrated |

```bash
.venv/bin/python tools/tracelog.py 04-1200.log
```

What it should answer, as the trials of the 135 did (docs/protocol.md): the chip's generation (`bcdDevice`), the state
after power-on, the codes of the buttons, whether the line exposure can be chosen freely and which is the shortest after
which the noise hardly falls, what the gain does to the noise, where each colour is cut off, the noise of the dark, how
well the carriage returns to a line, and what lies in the two rows of the sensor before pyopticfilm joins them.

The recordings of steps 2 to 11 show pyopticfilm's sequences, not Plustek's. They say how the scanner answers. A driver
of our own takes its sequences from the maker's settings and the recordings of SilverFast; pyopticfilm's code (GPL) is
not copied into OptiScan (MIT).
