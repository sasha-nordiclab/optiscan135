# NordicLab OptiScan 135: protocol notes

What is known about how the scanner works and how it is talked to, with the source of every fact. This page is the
contents; the notes themselves are in [protocol/](protocol), a file for each subject. The code quotes them by name, as in
`docs/protocol.md, "Motor tables"`: look for the name on this page, and if it is not here search the files for it (a few
names are of a paragraph, not of a section).

Device: Plustek OpticFilm 135, USB `07b3:1422`, product string "Film Scanner",
bcdDevice `0x0702`, vendor-specific class, one interface with three endpoints.
3600 dpi, motorized film holder, no infrared channel. The other models have pages of their own:
[135i](protocol/opticfilm-135i.md), [8200i and 8300i](protocol/opticfilm-8200i.md).

## How to read them

The notes were written as the work went on, so a section says when it was written and whether it has run on a scanner. Within
a file the order is by subject. Where two sections disagree, the later date holds.

Each statement says where it comes from:

- **[mac]** disassembly of the vendor macOS driver, `ScanApi.framework` 1.0.0.18
  (x86_64, built 2020, C++ symbols present)
- **[cfg]** the vendor config `ScanInfoVID_07B3_PID_1422.plist` in that framework
- **[135i]** protocol notes of `cgillinger/opticfilm135i-linux`, taken from USB
  captures of the Windows driver on the OpticFilm 135i (`07b3:1436`)
- **[trace]** a recording of the USB traffic of the vendor's program (`captures/`, `recordings/`; how one is made:
  [tools/usbtrace](../tools/usbtrace/README.md))
- **[sane]** the headers of the SANE genesys backend, for related chips
- **[hw]** read from or seen on a real scanner

New here? Read [The chip, its USB requests and registers](protocol/chip.md), then
[Start, load, eject and quit](protocol/session.md), then [Image data and calibration](protocol/calibration.md).
Before anything is sent to a scanner: ["Safety"](protocol/session.md#safety).

## Contents

### [The chip, its USB requests and registers](protocol/chip.md)

What goes over the cable: the kinds of transfer, the registers with names, the vendor's settings file, its log and how its traffic is recorded, the system clock.

- [Chip](protocol/chip.md#chip)
- [Transport](protocol/chip.md#transport)
- [Status registers](protocol/chip.md#status-registers)
- [Vendor config](protocol/chip.md#vendor-config)
- [Vendor debug log](protocol/chip.md#vendor-debug-log)
- [USB trace of a vendor scan](protocol/chip.md#usb-trace-of-a-vendor-scan)
- [Register names](protocol/chip.md#register-names)
- [The system clock (read 2026-12-18)](protocol/chip.md#the-system-clock-read-2026-12-18)

### [The holder and the motor](protocol/holder.md)

How the holder is moved: the sensors that tell where it stands, the tables the motor runs up by, the size of a step and the speed of the moves without a picture, stopping the motor.

- [Holder moves](protocol/holder.md#holder-moves)
  - [Motor tables](protocol/holder.md#motor-tables)
- [A quieter motor on the scanner (2026-12-08)](protocol/holder.md#a-quieter-motor-on-the-scanner-2026-12-08)
- [Faster idle moves: the trial (written and run 2026-12-10)](protocol/holder.md#faster-idle-moves-the-trial-written-and-run-2026-12-10)
- [Every move in eighth steps (2026-12-08)](protocol/holder.md#every-move-in-eighth-steps-2026-12-08)
- [The long way home in eighth steps on a 135i (2026-12-25)](protocol/holder.md#the-long-way-home-in-eighth-steps-on-a-135i-2026-12-25)
- [Motor stop (tested 2026-12-07)](protocol/holder.md#motor-stop-tested-2026-12-07)

### [Start, load, eject and quit](protocol/session.md)

The order the scanner has to be talked to in, from switching on to standby, what it answers at each step, and what goes wrong when the order is broken. Read "Safety" here before sending anything.

- [Safety](protocol/session.md#safety)
  - [Unwanted motor run, 2026-12-07](protocol/session.md#unwanted-motor-run-2026-12-07)
  - [Cause: start-up block sent again after the holder was removed](protocol/session.md#cause-start-up-block-sent-again-after-the-holder-was-removed)
- [Our init, first writes (2026-12-07)](protocol/session.md#our-init-first-writes-2026-12-07)
- [Vendor start with no holder (2026-12-07)](protocol/session.md#vendor-start-with-no-holder-2026-12-07)
- [Cold start, step by step](protocol/session.md#cold-start-step-by-step)
  - [On the scanner, no holder (2026-12-07)](protocol/session.md#on-the-scanner-no-holder-2026-12-07)
  - [On the scanner, with a holder (2026-12-07)](protocol/session.md#on-the-scanner-with-a-holder-2026-12-07)
  - [On the scanner, holder left loaded (2026-12-07)](protocol/session.md#on-the-scanner-holder-left-loaded-2026-12-07)
- [Holder load](protocol/session.md#holder-load)
- [Whole session](protocol/session.md#whole-session)
  - [Quit after a scan](protocol/session.md#quit-after-a-scan)
  - [Interrupt bytes and the eject](protocol/session.md#interrupt-bytes-and-the-eject)
  - [The start-up move again: an inch at a time (written 2026-12-10, run on the scanner that evening)](protocol/session.md#the-start-up-move-again-an-inch-at-a-time-written-2026-12-10-run-on-the-scanner-that-evening)
  - [The Eject button during a pass (written 2026-12-10; the page's button ran on the scanner)](protocol/session.md#the-eject-button-during-a-pass-written-2026-12-10-the-pages-button-ran-on-the-scanner)
  - [The eject without the standby, and the next holder loaded (written 2026-12-10; the eject ran on the scanner 2026-12-10, the load after it stopped once and its change has not run)](protocol/session.md#the-eject-without-the-standby-and-the-next-holder-loaded-written-2026-12-10-the-eject-ran-on-the-scanner-2026-12-10-the-load-after-it-stopped-once-and-its-change-has-not-run)
  - [Same film or a new strip after Eject (the editor, written 2026-12-10, not run on the scanner)](protocol/session.md#same-film-or-a-new-strip-after-eject-the-editor-written-2026-12-10-not-run-on-the-scanner)
  - [A holder deeper in than the home sensor: `eject` (2026-12-07)](protocol/session.md#a-holder-deeper-in-than-the-home-sensor-eject-2026-12-07)
  - [A pass cancelled from the editor (2026-12-09 22:03, once)](protocol/session.md#a-pass-cancelled-from-the-editor-2026-12-09-2203-once)

### [Image data and calibration](protocol/calibration.md)

How the lines of a picture arrive, and how the scanner is set before a pass: the levels of the converter, the dark and white lines, the shading table, the lamp.

- [Image data](protocol/calibration.md#image-data)
- [Calibration](protocol/calibration.md#calibration)
  - [From levels to codes](protocol/calibration.md#from-levels-to-codes)
  - [What the vendor's levels leave uncorrected (2026-12-07)](protocol/calibration.md#what-the-vendors-levels-leave-uncorrected-2026-12-07)
    - [The green streak of the vendor's scans (2026-12-08)](protocol/calibration.md#the-green-streak-of-the-vendors-scans-2026-12-08)
  - [Dark lines at the line period of the pass (written 2026-12-07, run once that day)](protocol/calibration.md#dark-lines-at-the-line-period-of-the-pass-written-2026-12-07-run-once-that-day)
    - [The scan with these dark lines on the scanner (2026-12-07 18:29)](protocol/calibration.md#the-scan-with-these-dark-lines-on-the-scanner-2026-12-07-1829)
  - [Lamp brightness (read 2026-12-07)](protocol/calibration.md#lamp-brightness-read-2026-12-07)
  - [The raised lamp current against the factory lamp (2026-12-11)](protocol/calibration.md#the-raised-lamp-current-against-the-factory-lamp-2026-12-11)

### [Exposure, gain and noise](protocol/exposure.md)

How long a line is exposed, for all colours or for each, where the sensor stops being linear, how much of the noise is the scanner's, and joining a short exposure with a long one.

- [Longer exposure in the vendor driver (read 2026-12-07)](protocol/exposure.md#longer-exposure-in-the-vendor-driver-read-2026-12-07)
- [An exposure between the whole ones (written 2026-12-09, run once that day by `frametest`)](protocol/exposure.md#an-exposure-between-the-whole-ones-written-2026-12-09-run-once-that-day-by-frametest)
- [Exposure per colour (read 2026-12-07, tried once that day)](protocol/exposure.md#exposure-per-colour-read-2026-12-07-tried-once-that-day)
  - [The trial on the scanner (2026-12-07 18:51)](protocol/exposure.md#the-trial-on-the-scanner-2026-12-07-1851)
  - [The trial again, registers before the readout (2026-12-07 19:08)](protocol/exposure.md#the-trial-again-registers-before-the-readout-2026-12-07-1908)
- [Planned (2026-12-07, not written)](protocol/exposure.md#planned-2026-12-07-not-written)
- [Trials on the scanner, in order (planned 2026-12-07; all six run that day, trial 3 twice)](protocol/exposure.md#trials-on-the-scanner-in-order-planned-2026-12-07-all-six-run-that-day-trial-3-twice)
- [Gain codes against exposure: two trials (written 2026-12-07, both run that day)](protocol/exposure.md#gain-codes-against-exposure-two-trials-written-2026-12-07-both-run-that-day)
- [The sweep with the slot empty (2026-12-11)](protocol/exposure.md#the-sweep-with-the-slot-empty-2026-12-11)
- [The sweep on the scanner (2026-12-07)](protocol/exposure.md#the-sweep-on-the-scanner-2026-12-07)
- [Scanner noise against film grain from two repeated passes (2026-12-07)](protocol/exposure.md#scanner-noise-against-film-grain-from-two-repeated-passes-2026-12-07)
- [The frame test on the scanner (2026-12-07 19:15)](protocol/exposure.md#the-frame-test-on-the-scanner-2026-12-07-1915)
  - [Where the sensor stops being linear, from the frame test (read 2026-12-07)](protocol/exposure.md#where-the-sensor-stops-being-linear-from-the-frame-test-read-2026-12-07)
- [Joining a short and a long exposure (written 2026-12-07)](protocol/exposure.md#joining-a-short-and-a-long-exposure-written-2026-12-07)

### [Kinds of pass: preview, resolutions, frame by frame](protocol/passes.md)

What passes there are besides the whole strip at 3600 dpi: the 300 dpi preview, the other resolutions, one frame at a time, several frames in one go.

- [Other resolutions in the vendor driver (read 2026-12-07; 300 dpi run once that day by `prescan`)](protocol/passes.md#other-resolutions-in-the-vendor-driver-read-2026-12-07-300-dpi-run-once-that-day-by-prescan)
- [Prescan and a second scan (written 2026-12-07, each run once that day)](protocol/passes.md#prescan-and-a-second-scan-written-2026-12-07-each-run-once-that-day)
- [Frame by frame (written 2026-12-07, run that day by `frametest` and once by `scan --plan`)](protocol/passes.md#frame-by-frame-written-2026-12-07-run-that-day-by-frametest-and-once-by-scan---plan)
- [A preview frame by frame](protocol/passes.md#a-preview-frame-by-frame)
- [Prescan and the scan frame by frame on the scanner (2026-12-07 20:23)](protocol/passes.md#prescan-and-the-scan-frame-by-frame-on-the-scanner-2026-12-07-2023)
- [Frames in one go forward (written 2026-12-10, run on the scanner that evening)](protocol/passes.md#frames-in-one-go-forward-written-2026-12-10-run-on-the-scanner-that-evening)
- [A shorter exposure after a longer one](protocol/passes.md#a-shorter-exposure-after-a-longer-one)
- [The pass at 7200 lines per inch on the scanner (2026-12-07 19:46)](protocol/passes.md#the-pass-at-7200-lines-per-inch-on-the-scanner-2026-12-07-1946)
- [The pass at 7200 with the film the other side up (2026-12-08 00:09)](protocol/passes.md#the-pass-at-7200-with-the-film-the-other-side-up-2026-12-08-0009)

### [Both rows of the sensor (sensor speed 1)](protocol/sensor-rows.md)

The settings of the sensor the vendor's program never uses, and how both of its rows are read and made into a picture.

- [Sensor settings the vendor does not use (read 2026-12-07; speed 1 tried once that day)](protocol/sensor-rows.md#sensor-settings-the-vendor-does-not-use-read-2026-12-07-speed-1-tried-once-that-day)
  - [Sensor speed 1 on the scanner (2026-12-07 19:30)](protocol/sensor-rows.md#sensor-speed-1-on-the-scanner-2026-12-07-1930)
  - [A pass at sensor speed 1 on the scanner (2026-12-08 10:30)](protocol/sensor-rows.md#a-pass-at-sensor-speed-1-on-the-scanner-2026-12-08-1030)
  - [Noise of pixel pairs at sensor speed 1 (from the trial above)](protocol/sensor-rows.md#noise-of-pixel-pairs-at-sensor-speed-1-from-the-trial-above)
  - [A whole pass at sensor speed 1 (written 2026-12-08)](protocol/sensor-rows.md#a-whole-pass-at-sensor-speed-1-written-2026-12-08)
  - [The whole pass at sensor speed 1 on the scanner (2026-12-08)](protocol/sensor-rows.md#the-whole-pass-at-sensor-speed-1-on-the-scanner-2026-12-08)
  - [Frame by frame at sensor speed 1 on the scanner (2026-12-08)](protocol/sensor-rows.md#frame-by-frame-at-sensor-speed-1-on-the-scanner-2026-12-08)
  - [Both rows by default: the normal scan and ultra resolution (2026-12-11)](protocol/sensor-rows.md#both-rows-by-default-the-normal-scan-and-ultra-resolution-2026-12-11)

### [Passes backwards, and several passes of a frame](protocol/there-and-back.md)

The holder read on its way back too, several passes of one frame with different exposures, and what their join keeps.

- [A pass backwards (written 2026-12-07, run once that day)](protocol/there-and-back.md#a-pass-backwards-written-2026-12-07-run-once-that-day)
  - [The pass backwards on the scanner (2026-12-07 20:53)](protocol/there-and-back.md#the-pass-backwards-on-the-scanner-2026-12-07-2053)
  - [There and back without the return (written 2026-12-07, run once that day)](protocol/there-and-back.md#there-and-back-without-the-return-written-2026-12-07-run-once-that-day)
  - [There and back on the scanner (2026-12-07 21:10)](protocol/there-and-back.md#there-and-back-on-the-scanner-2026-12-07-2110)
  - [There and back over a whole frame with two exposures (2026-12-07 21:23)](protocol/there-and-back.md#there-and-back-over-a-whole-frame-with-two-exposures-2026-12-07-2123)
  - [There and back with a pause before each reversal (2026-12-07 21:33)](protocol/there-and-back.md#there-and-back-with-a-pause-before-each-reversal-2026-12-07-2133)
- [Exposure per colour by passes there and back (written 2026-12-07, run once that day on one frame)](protocol/there-and-back.md#exposure-per-colour-by-passes-there-and-back-written-2026-12-07-run-once-that-day-on-one-frame)
  - [One frame on the scanner (2026-12-07 22:06)](protocol/there-and-back.md#one-frame-on-the-scanner-2026-12-07-2206)
  - [What the join keeps of the grain (2026-12-07)](protocol/there-and-back.md#what-the-join-keeps-of-the-grain-2026-12-07)
  - [There and back in the editor (written 2026-12-12, not run on the scanner)](protocol/there-and-back.md#there-and-back-in-the-editor-written-2026-12-12-not-run-on-the-scanner)
  - [`scan --plan --ultra`: two forward passes per frame (written 2026-12-07, run once that day, see below)](protocol/there-and-back.md#scan---plan---ultra-two-forward-passes-per-frame-written-2026-12-07-run-once-that-day-see-below)
  - [Ultra on the scanner: 3 + 12 and twice 3 (2026-12-07, each run once)](protocol/there-and-back.md#ultra-on-the-scanner-3--12-and-twice-3-2026-12-07-each-run-once)

### [A strip without idle moves](protocol/strip.md)

How the editor scans from wherever the holder stands, where the pictures of such passes lie against each other, the runs on the scanner, and a program that scans through the editor.

- [A strip without idle moves (written 2026-12-12, ran on the scanner the same day)](protocol/strip.md#a-strip-without-idle-moves-written-2026-12-12-ran-on-the-scanner-the-same-day)
  - [The runs on the scanner (2026-12-12) and the editor](protocol/strip.md#the-runs-on-the-scanner-2026-12-12-and-the-editor)
  - [A preview from where the holder stands (written 2026-12-12)](protocol/strip.md#a-preview-from-where-the-holder-stands-written-2026-12-12)
  - [Every scan from where the holder stands (written 2026-12-12)](protocol/strip.md#every-scan-from-where-the-holder-stands-written-2026-12-12)
  - [One plan from wherever the holder stands (written 2026-12-13)](protocol/strip.md#one-plan-from-wherever-the-holder-stands-written-2026-12-13)
- [The run of 2026-12-13 on the scanner: what the strip plans do and where their pictures lie](protocol/strip.md#the-run-of-2026-12-13-on-the-scanner-what-the-strip-plans-do-and-where-their-pictures-lie-hw)
- [Frames for NegPy through the editor's HTTP (written 2026-12-14, ran on the scanner the same day)](protocol/strip.md#frames-for-negpy-through-the-editors-http-written-2026-12-14-ran-on-the-scanner-the-same-day-hw)
  - [The runs of 2026-12-14](protocol/strip.md#the-runs-of-2026-12-14)

### [What the pictures hold](protocol/pictures.md)

Sharpness, grain, colour patches and dust measured on scans made with this driver, and against the vendor's program.

- [Sharpness from a blade (written 2026-12-07, run once that day)](protocol/pictures.md#sharpness-from-a-blade-written-2026-12-07-run-once-that-day)
  - [The blade on the scanner (2026-12-07 20:13)](protocol/pictures.md#the-blade-on-the-scanner-2026-12-07-2013)
- [The film the other side up (2026-12-07 23:18)](protocol/pictures.md#the-film-the-other-side-up-2026-12-07-2318)
- [Against the vendor's pass of the same film (read 2026-12-07)](protocol/pictures.md#against-the-vendors-pass-of-the-same-film-read-2026-12-07)
- [The modes against each other and against the vendor program (2026-12-08)](protocol/pictures.md#the-modes-against-each-other-and-against-the-vendor-program-2026-12-08)
- [Sharpness of a frame joined in the editor against one pass (measured 2026-12-12, no new scanner run)](protocol/pictures.md#sharpness-of-a-frame-joined-in-the-editor-against-one-pass-measured-2026-12-12-no-new-scanner-run)
- [Red patches on the holder beside a frame joined from several passes (seen 2026-12-12, no new scanner run)](protocol/pictures.md#red-patches-on-the-holder-beside-a-frame-joined-from-several-passes-seen-2026-12-12-no-new-scanner-run)
- [Dust without infrared (written 2026-12-07)](protocol/pictures.md#dust-without-infrared-written-2026-12-07)

### [Infrared and dust](protocol/infrared.md)

The infrared bit on a 135, how a 135i scans infrared, and how its picture is read for dust.

- [The infrared bit of the 135i on the 135 (trial of 2026-12-08)](protocol/infrared.md#the-infrared-bit-of-the-135i-on-the-135-trial-of-2026-12-08)
- [How the 135i scans infrared (read 2026-12-12)](protocol/infrared.md#how-the-135i-scans-infrared-read-2026-12-12)
- [Infrared lines of a 135i read for dust (2026-12-18)](protocol/infrared.md#infrared-lines-of-a-135i-read-for-dust-2026-12-18)
  - [The stored infrared pass and the marks of the Dust window (written 2026-12-18)](protocol/infrared.md#the-stored-infrared-pass-and-the-marks-of-the-dust-window-written-2026-12-18)
  - [A second look for small dust (2026-12-27)](protocol/infrared.md#a-second-look-for-small-dust-2026-12-27)

### [The OpticFilm 135i](protocol/opticfilm-135i.md)

What the vendor's driver does for a 135i, the recordings of owners, the 135i's own sequences here and what has run on owners' scanners.

- [The 135i in the vendor driver of 2025 (read 2026-12-07)](protocol/opticfilm-135i.md#the-135i-in-the-vendor-driver-of-2025-read-2026-12-07)
- [A recording sent again (written 2026-12-13, removed 2026-12-22)](protocol/opticfilm-135i.md#a-recording-sent-again-written-2026-12-13-removed-2026-12-22)
- [The first recordings of a 135i (read 2026-12-17)](protocol/opticfilm-135i.md#the-first-recordings-of-a-135i-read-2026-12-17)
- [Recordings of a 135i with VueScan (read 2026-12-18)](protocol/opticfilm-135i.md#recordings-of-a-135i-with-vuescan-read-2026-12-18)
- [The 135i recordings worked through (2026-12-18)](protocol/opticfilm-135i.md#the-135i-recordings-worked-through-2026-12-18)
- [The second recordings of the first 135i owner (read 2026-12-18)](protocol/opticfilm-135i.md#the-second-recordings-of-the-first-135i-owner-read-2026-12-18)
- [The second recordings of the second 135i owner (read 2026-12-19)](protocol/opticfilm-135i.md#the-second-recordings-of-the-second-135i-owner-read-2026-12-19)
- [The 135i's own sequences (written 2026-12-19)](protocol/opticfilm-135i.md#the-135is-own-sequences-written-2026-12-19)
  - [The scan with infrared (Toggle), written 2026-12-19](protocol/opticfilm-135i.md#the-scan-with-infrared-toggle-written-2026-12-19)
  - [An infrared pass of its own (written 2026-12-19, on no recording)](protocol/opticfilm-135i.md#an-infrared-pass-of-its-own-written-2026-12-19-on-no-recording)
  - [Frames at 7200 dpi (written 2026-12-28, on no scanner)](protocol/opticfilm-135i.md#frames-at-7200-dpi-written-2026-12-28-on-no-scanner)
  - [Everything on an owner's 135i (2026-12-21, Scanner Tester 0.8.0)](protocol/opticfilm-135i.md#everything-on-an-owners-135i-2026-12-21-scanner-tester-080-hw)
  - [The second run of our driver on that 135i (2026-12-22, Scanner Tester 0.10.0)](protocol/opticfilm-135i.md#the-second-run-of-our-driver-on-that-135i-2026-12-22-scanner-tester-0100-hw)
  - [Pins that differ from one 135i to another (2026-12-21)](protocol/opticfilm-135i.md#pins-that-differ-from-one-135i-to-another-2026-12-21)
  - [Trials by owners, written 2026-12-19](protocol/opticfilm-135i.md#trials-by-owners-written-2026-12-19)

### [The OpticFilm 8200i and 8300i](protocol/opticfilm-8200i.md)

The scanners whose holder is pushed by hand, a frame at a time.

- [The OpticFilm 8200i Ai](protocol/opticfilm-8200i.md#the-opticfilm-8200i-ai)
- [The OpticFilm 8300i](protocol/opticfilm-8200i.md#the-opticfilm-8300i)

Inside, in bold at the beginning of a paragraph: the driver, the way home, a scanner already started, the buttons, exposure by the
frame, infrared at a lower resolution, infrared after the preview, the columns at 7200 dpi, run by our driver, not tried.
