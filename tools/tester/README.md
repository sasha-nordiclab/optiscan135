# Scanner tester

An application for Mac and Windows, for owners of any Plustek OpticFilm scanner, a PrimeFilm 1800 AFL or a Reflecta RPS 10M who want to help OptiScan support it. It needs no
terminal: a checklist on the left, one step at a time on the right, one file on the Desktop at the end.

Download for a Mac (Apple silicon or Intel) or a Windows PC: [releases](https://github.com/sasha-nordiclab/optiscan135/releases), "Scanner Tester".

## What it does

1. Finds the scanner on USB and names the model (`plan.py`, 21 USB ids; other Plustek ones are tested under their USB id, paper scanners
   are refused).
2. Lets the person choose the scanning program they use: QuickScan Plus or VueScan, with a PrimeFilm 1800 AFL or a Reflecta RPS 10M CyberView X or VueScan. SilverFast is not offered.
3. Asks what is written on the scanner (the 8300i SE and Ai look the same over USB) and which checks to make. The ones
   needed for that model are ticked: the less is known of it, the more of them.
4. Watches the scanner being switched off for 30 seconds and on again, then records the USB traffic (`tools/usbtrace`) while
   the person makes each check in their program: opening it without a scan, 3600 dpi, infrared, 1200 dpi, the highest
   resolution, 120 film, a whole 35 mm strip (120, 120 Pro), a panorama (135, 135i), slides, multi-exposure, other resolutions, an empty holder, a cancelled scan, the buttons. Each
   recording is measured at once: commands, image data, button signals, USB errors. With a 135i the tester also reads from
   the register writes whether infrared was on (`infrared.py`) and says so when a scan "with infrared" has none, or a
   plain one has it; its own steps are a preview with infrared, two exposures (VueScan's Lock exposure) and, not ticked,
   black-and-white film without and with infrared.
5. Asks after each recording whether the scanner behaved as usual.
6. Packs the recordings, `report.md`, `state.json` and the saved pictures the person ticked into one zip: of a step
   recorded several times the last whole recording, all of them only if the person ticks so. The home folder, the user's
   name and e-mail addresses are taken out of the texts.

While a program is recorded the tester does not open the scanner and sends it nothing: only that program drives it. The trials
of our own driver, below, do open it and send it commands. Nothing is sent over the
internet. The installed program is not changed on disk; a copy of it, which may share its settings and licence, signed ad hoc so that macOS lets the recorder in, is made
in `~/OptiScan Scanner Tester/programs` for each recording and deleted when the recording ends. Copies found there at the
start (testers before 0.5 never deleted them) are shown on the first page and deleted when the person agrees; nothing
outside that folder is touched, least of all a program's own settings and licence files in the Library folders. A closed
window loses nothing: choosing the same scanner goes on with the test that was not packed.

## The trials of OptiScan's own driver

On a Mac, with a 135i, an 8200i (`1825`) or an 8300i, "OptiScan's own driver (trial)" can be chosen as the program. Nothing is
recorded then: each step has commands of our driver, sent one at a time when the person presses their button, in the order
of least risk (`_trials_8200i`, `_trials_8300i` and `trials` in `plan.py`). `drive.py` has them:

- A command calls what the application calls (`of135i.Run`, `strip135i.run`, `driver8200i.Run`) and has no transfer of its
  own; the tests compare what both send.
- `COMMANDS` names the driver's step each stands for. While a command runs, `OPTISCAN_TRIAL` holds the steps that command
  needs and no other (`opens`, from `of135i.steps_needed`), so a step that is not named is refused before anything is sent.
- `starts` tells from which states a command starts, by the drivers' own tables. The page makes the next command of the
  step that starts from the state read last its main button (`due`).
- A command that was refused, stopped, ended early or died of an error is followed by a sentence that says what to do next,
  by the state read after it (`way_on`): a command of the step, one of another step that brings a holder or a carriage
  home, or the switch.
- A scan asks for the room it needs, 5.6 GB at 7200 dpi. What brings the holder out never does. A 135i's scan is ended while
  the holder can still be brought home when the disk is about to fill.
- The scans stay on the owner's disk. The file has the logs, the reports and small copies; of a scan at 7200 dpi also a
  piece of 1024 by 1024 pixels as it is, to see how the two rows of the sensor lie beside each other.

## The PrimeFilm 1800 AFL

It pulls the bare strip in, so its steps (`_checks_strip`) speak of film and not of a holder, and none scans without film: the
vendor's driver waits for a sensor of the film's way without an end, and has been seen to hang there. Every step says what to do then.
It is tested on Windows only: CyberView X for a Mac is a PowerPC program, and VueScan needs it. Our driver has no commands for it.

## The Reflecta RPS 10M

Pacific Image's PrimeFilm XAs under Reflecta's name (`05e3:0144`, which the RPS 10S has too, so the person is asked what is written
on the scanner). It feeds the bare strip like the 1800 AFL and has the same kind of steps, with resolutions of its own: the
basic scan at 5000 dpi, then with infrared (Magic Touch in CyberView X, Infrared clean in VueScan), 2500, 10000 dpi, three
frames, two exposures (VueScan); not ticked multi-exposure, a slide, other resolutions, a cancelled scan. The tester cannot
read from a recording whether its infrared was on. It is offered on a Mac and on Windows, with CyberView X or VueScan.
It is another machine than the 1800 AFL: SCSI commands through a parallel port the USB chip stands for (SANE's
`pieusb_usb.c`), with the vendor requests `04` and `0c` the recorders already know and the picture on a bulk pipe. Nobody
has recorded one with the tester; whether the recorder for a Mac hears CyberView X is not known. Our driver has no commands for it.

## Try it and build it

    .venv/bin/python -m tools.tester.server --pretend 1b00

shows every page at http://127.0.0.1:8150/ with a made-up scanner of that USB id. `zsh tools/tester/build.sh` makes the
application and its zip in `local/testerbuild`, for the kind of Mac it runs on.

## On Windows

There the scanning program is not copied: USBPcap, a driver the person installs once, records the USB traffic, and the person
opens the program and presses Finish the recording. USBPcap needs an administrator, so `windows.py` starts the tester once more for each recording
and Windows asks. It records the controller the scanner hangs on with every device on it, a keyboard too; `pcap.py` keeps only
the device whose descriptor is the scanner's, writes it in the format of `tools/usbtrace`, and the raw file is deleted as
soon as that log is whole. If the disk is too full to write it, the raw file stays and the page offers to read it again;
raw files left by a tester that crashed are deleted at the next start. A recording that ended by itself (disk almost
full, USBPcap gone) or has holes (transfers shorter than sent, requests without an answer) is said to be so on the page
and in the report.
The scanner's own driver stays as it is. `--pretend 1b00 --windows` shows these pages; `build_windows.py` and
`.github/workflows/tester.yml` build the program on GitHub.

## On a Mac

The application is not signed with an Apple developer certificate, so macOS refuses the first start: System Settings >
Privacy & Security > Open Anyway.

## The models

| USB id | Model | Chip | What is known | Source |
|---|---|---|---|---|
| 0807, 0c04, 0c07, 0c12, 0c13 | 7200, 7200i, 7200 v2, 7300, 7500i | GL842, GL843 | register tables, scans | SANE `genesys` |
| 0c3a, 0c3b | 7400, 7600i, each v1 (`0400`) and v2 (`0605`) | GL843, GL845 | scans | SANE, pyopticfilm |
| 130c, 130d | 8100, 8200i | GL845 | scans | SANE, pyopticfilm |
| 1824, 1825 | 8100 V2, newer 8200i | GL128 | scans | pyopticfilm; SANE the 1825 without infrared |
| 181f | 8300i SE, Ai | GL128 | the SE scans; the Ai is said to be the same machine with other software, its id is not confirmed | pyopticfilm, shops |
| 1422 | 135 | GL126 | everything here | `docs/protocol.md` |
| 1436 | 135i | GL128 | scans from VueScan recordings | pyopticfilm, Plustek's settings file |
| 182f | 9000i Ai | not known | a settings file that differs from the 8300i's in one value | Plustek's 135i package; the name from negaflow-scanner-sane |
| 1820 | no name found | not known | a settings file close to the 8300i's, 7200 dpi, infrared | Plustek's 135i package |
| 1406 | 120 | not known | a settings file: 10600 dpi sensor, infrared | Plustek's 135i package; the name from VueScan |
| 1b00 | 120 Pro | not known | nothing but the id and 5300 dpi optical; Plustek and SilverFast support it on macOS | VueScan's and SilverFast's pages |
| 2770:0119 | Pacific Image PrimeFilm 1800 AFL, MediaX SilverScan 1800AFL | SQ "Scan08" | the wire format, a register map, the order of a scan; no whole recording | [MattLD13/FilmScanner](https://github.com/MattLD13/FilmScanner), a real scanner; VueScan's page has the same id |
| 05e3:0121 | the same name | not known | nothing; one source gives this id, no scanner with it has been seen | aalkaswan/1800i-reloaded |
| 05e3:0144 | Reflecta RPS 10M, Pacific Image PrimeFilm XAs; Reflecta RPS 10S | not known | scans, after a short trial by one owner (model number `48`); no recording of its own program | SANE `pieusb` (`pieusb.conf.in`, sane-devel 2021-08); the ids from VueScan's pages |

The ids without a vendor are Plustek's, `07b3`. The PrimeFilm 1800, 1800i and 1800u (`05e3:0120`) are other machines and not in the list.

Plustek's change list (2022-11-18) also names `1440` as a new board for the 120, while the settings file `1440` describes a
paper scanner; such a device is tested as unknown.

## Files

`plan.py` models, programs and the texts of the steps; `run.py` the state of a test, the check of a recording, the archive;
`infrared.py` whether a 135i's recording holds infrared; `drive.py` the trials of OptiScan's own driver on a 135i (`optiscan/plustek/model135i/of135i.py`, `optiscan/plustek/model135i/strip135i.py`), an 8200i and an 8300i (`optiscan/plustek/model8200i/driver8200i.py`);
`mac.py` USB list, program copy and start; `windows.py` and `pcap.py` the same for Windows; `server.py` requests; `static/` the page
(`index.html`, `tester.js`, `tester.css`); `entry.py` the window; `build.sh` builds the Mac application and `build_windows.py` the
Windows one.
Tests: `tests/tooling/test_tester.py`.

## Not tried

Never run on a real scanner, only on the made-up ones: of the 8200i's trials the slow scan in motor steps of half the size, of the
135i's a load asked for again after the rollers missed the holder, and the steps of the PrimeFilm. A whole scan of an 8200i at 7200 dpi
has run on an SE only, from a checkout; on an Ai one was stopped by hand. The other trials of our driver have run on an owner's scanner:
the 135i's and the 8200i's (an Ai) by 2026-12-22, the 8300i's (an SE) on 2026-12-26. On no recording: infrared at 1200 dpi on an 8200i.

Three owners of a 135i have recorded with it: QuickScan Plus on an Intel Mac (tester 0.2 with 2.8.8.1, whose "infrared" scan held
no infrared, and 0.4.1 with 2.8.8.2, whose infrared scan is a real one), VueScan 9.8.60 on Windows with USBPcap
(0.4.1 and 0.4.3) and QuickScan Plus there (0.5.1), and QuickScan Plus on an Apple silicon Mac (0.5.0). Linux is not supported.

SilverFast 9 was tried by one owner on a Mac (8200i, 2026-12-17): the re-signed copy warned that its connection to
LaserSoft was not secure, and the owner's installed SilverFast then showed a licence error, later reported as working
on mobile data and failing on the home Wi-Fi. The tester changed no network setting and wrote nothing outside its own
folder, but testers 0.2 to 0.4.3 never removed the copy: it stayed in `~/OptiScan Scanner Tester/programs`. The cause is
not proved. SilverFast is no longer offered on any system, and since 0.5.0 a copy left behind is offered for removal at
the start. VueScan may refuse to run as a copy too, or ask for its licence again.

## Versions

- **0.13.0** (2027-01-01). The Reflecta RPS 10M (Pacific Image PrimeFilm XAs), on a Mac and on Windows, with CyberView X or VueScan: the
  steps of the 1800 AFL at 5000, 2500 and 10000 dpi, a scan with infrared, and not ticked multi-exposure. The other scanners are
  tested as before. Run only with the made-up scanner; not released.
- **0.12.0** (2026-12-27). The PrimeFilm 1800 AFL of Pacific Image, on Windows, with CyberView X or VueScan: opening, the film in and
  out, a preview, 1800 and 900 dpi, three frames, two exposures (VueScan); not ticked a slide, other resolutions, a cancelled
  scan. Only programs that can drive the chosen scanner are offered. The Plustek scanners are tested as before. Run only with
  the made-up scanner.
- **0.11.0** (2026-12-22). After the first owner of an 8200i Ai ran every new step of 0.10.0. Ticked now for an 8200i: a slow scan
  (3600 dpi, exposure 3.7) as it is and in motor steps of half the size, to make OptiScan's longer passes quieter, and a whole
  scan at 7200 dpi. What has run is still in the list. A scan stopped before its pass whose carriage came home by itself is asked for
  again before the way home. A Stop pressed by the person
  counts in the steps made for a stop. The trials of the 135i and the 8300i are the same;
  every one of the 135i has gone through on one scanner now, and the texts say so. Run only on the made-up scanner.
- **0.10.0** (2026-12-22). The first trials of an 8300i: the state, the start, 1200 dpi, a scan ended early, twice the light and
  1200 dpi right after it, infrared at 1200 dpi, 3600 dpi. The 8200i: the start of a scanner that is started already,
  1800 dpi, twice the light, the carriage brought home after a scan that was given up before its pass, infrared at
  1200 dpi. The 135i: switched on with the holder in the slot, two scans and two previews with the holder left inside, a
  scan after a stopped one, the next strip straight after an eject, a holder left inside on purpose, 7200 dpi. The three
  exposures of one frame were in 0.9.0 already. After a command that did not go through the page says what to press next.
  What has gone through before is still in the list, and its text says that it can be skipped.
- **0.9.0** (2026-12-21). After the first owner's run of 0.8.0, in which every step went through on a real 135i. The driver
  inside has what that run asked for: a load whose rollers missed the holder can be made again, the scanner is known after
  a holder taken out and put back, after a stopped scan and after an eject, and the passes of a strip are planned so that
  no frame loses its edge. Ticked now is what tries that: three loads in a row, the holder taken out and put back, a scan
  with an eject twice, a scan stopped early twice, the two frames again, and two new rounds: a strip of six frames, and a
  frame at exposures 1, 2 and 4. About 35 minutes. What has gone through before is still there, not ticked. The 8200i's
  trials are unchanged. Run only on the made-up scanner.
- **0.8.0** (2026-12-21). What is still not known of the 135i, in thirteen steps; about 45 minutes with all of them, and
  they can be made in several sittings. New: the start, the load and the way out three times without switching off
  (the load stopped in two of five tries on one scanner); a start with the holder in the slot and closed again; two
  strips in a row at 1200; and OptiScan's own passes (`optiscan/plustek/model135i/strip135i.py`, the calls the editor makes): a
  preview to the far end and home, a preview and two frames on the way back at exposures 1 and 2, a frame and its
  infrared alone at 1800, a preview stopped early. The driver inside has the repairs of 2026-12-20 and 21: the scan with
  infrared waits for the chip after its white lines; quit, eject and load take the states real scanners were found in; the
  holder in the slot is taken out and pushed in again for a unit that sends no signal. After an eject the scanner has to be
  switched off: the load after it is not written. The Mac program carries numpy now. The 8200i's trials are unchanged.
  Run only on the made-up scanner.
- **0.7.2** (2026-12-20). A scan of a 135i can be stopped: the button **Stop the scan**, also in the scan with
  infrared, and a step of its own, **Scan and stop early**, that ends a scan at 3600 after a quarter of it. The driver
  ends the pass as Plustek's program does and the scanner brings the holder home. It has not run on a 135i yet.
- **0.7.1** (2026-12-20). After the first answers of two owners on 2026-12-20. The 135i, whose scans at 1200 and 3600 went
  through on a real scanner: the scan with infrared waits for the chip to stop after the white lines (it gave up there);
  a load that stopped on its way is no longer read as "holder inside"; a new step, not ticked, moves a holder left
  inside an inch out at a time (`start.BringOut135i`: on no recording, never run). The 8200i: the step of the dark lines
  is gone, because the carriage may stand just off its sensor after it and no command goes on from there; so is the scan
  with no holder, which VueScan's recording has answered; Stop the scan takes effect in the pass only, where the way home
  is on record. Mac: the recorder is a new file every time: macOS killed VueScan when an older tester's had been written over.
- **0.7.0** (2026-12-20). The OpticFilm 8200i with USB id 1825, after its first owner's recordings. On a Mac
  "OptiScan's own driver (trial)" can be chosen: read the state, the dark lines with the carriage at home, a preview,
  1200 dpi, a scan ended early, 3600 dpi, infrared, no holder (`optiscan/plustek/model8200i/driver8200i.py`). A scan can be ended with Stop
  the scan. With VueScan the steps ticked are what the first recordings lack: the state right after switching on, a scan
  with no holder, VueScan ended in the middle of a scan, the state after that and how VueScan recovers. Run only on a
  made-up scanner and against the recordings: no real 8200i has had these commands. The 135i's trials are unchanged.
- **0.6.1** (2026-12-19). After the first run of the driver's trials on a real 135i (start, load and the way out went
  through; no scan was reached): "Take the holder in" also works when the holder was pushed in before the button was
  pressed, which the driver refused as a state it did not know, and every trial now begins with the scanner switched
  off and on, because a start with the holder taken out after "Bring the holder out" is on no recording and is
  refused.
- **0.6.0** (2026-12-19). A 135i on a Mac: besides the scanning programs, "OptiScan's own driver (trial)" can be
  chosen. Nothing is recorded then: the commands of our driver (`optiscan/plustek/model135i/of135i.py`) are sent one at a time, each
  when the owner presses its button: read the state (no write), start, take the holder in, bring it out, scan at
  1200 and at 3600, eject, scan with infrared. A command writes only when the scanner reads as in the recordings
  it was written from; one that stops half-way sends nothing more and asks what the owner saw. The file holds the
  logs, the reports and small copies of the scans. `drive.py`; the application now carries libusb and the driver.
  Run only on the made-up scanner: no real 135i has had these commands.

- **0.5.1** (2026-12-19). The 135i: the checks ticked from the start are the recordings nobody has sent yet with
  that program. QuickScan Plus: 7200 dpi, the other resolutions, a cancelled scan, an empty holder, a preview with
  infrared, the panorama. VueScan: the two exposures and the preview with infrared. What is on record (the scans at
  3600 with infrared and at 1200, the buttons) is still offered, unticked.
- **0.5.0** (2026-12-18). The 135i: the tester checks each recording for infrared; clearer steps for QuickScan Plus and
  VueScan (Infrared clean is on VueScan's Filter tab and needs a colour film as Media); new steps Preview with infrared,
  Scan with two exposures (VueScan) and Scan black-and-white film (optional). Mac: the copy of the program is deleted
  after every recording, leftovers of older versions are offered for removal, the recorder is loaded from the tester's
  folder without the download mark, a program that does not quit is stopped after 20 s. Windows: a full disk no longer
  loses a recording or leaves half a log in the archive; a recording that ended by itself or has holes is reported; raw
  recordings left by a crash are deleted at the next start. Both: only the last whole recording of a step is packed
  unless asked; e-mail addresses are taken out; the last page no longer asks for a public link first.
- **0.4.3** (2026-12-17). SilverFast is no longer offered.
- **0.4.1**. Opens at once; a build for Intel Macs. **0.4**. Windows, recording with USBPcap.
