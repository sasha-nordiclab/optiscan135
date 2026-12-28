# The OpticFilm 135i

What the vendor's driver does for a 135i, the recordings of owners, the 135i's own sequences here and what has run on owners' scanners.

Part of the [protocol notes](../protocol.md); the marks in square brackets that say where a statement comes from
are explained there.

## The 135i in the vendor driver of 2025 (read 2026-12-07)

From the installer `OpticFilm135i_V2.8.8.2_12L` (QuickScan Plus 2.8.8.2,
`ScanApi` built 2025-11-18, x86_64 and arm64; the driver read everywhere else
in these notes is the one of QuickScan Plus 2.5.3.2, built 2020-06-05) and the
help guide of the 135i, version 1.3. Unpacked and read, not installed, not
run. **[cfg]** **[mac]**

- The settings of the 135 (`ScanInfoVID_07B3_PID_1422.plist`) are the same in
  both drivers but for `StandbyOffTime` (10, now 15). The new driver brings
  nothing for the 135.
- The driver's own change list (`Resources/Modify`) names no change to
  calibration, exposure or the pass of the film scanners: stand-by, the
  holder loader of the 135i, new models.
- The settings of the 135i (`PID_1436`) did change between the two drivers,
  and they are for the same chip, the same line of 10400 pixels and the same
  `Speed1` and `Speed2` tables as the 135:
  - `LINEGAIN` 0xd600 in every mode (it was 0x10000; the 135 has 0x14000):
    the white line of the front-end calibration is aimed at 0.84 of full
    scale, not above it. Our own levels aim at 0.75 for the reason given in
    ["What the vendor's levels leave uncorrected"](calibration.md#what-the-vendors-levels-leave-uncorrected-2026-12-07). `PIXELGAIN` 0x14000,
    0x14800, 0x15600 without infrared, 0xf000 with it; `LINEDARK` 0x300 and
    `PIXELDARK` 0x200 as on the 135.
  - The last number of `AREASHADING` is 0 (the 135 has 1).
  - Reg 0x90 = 00 2a f8 in every mode: `EXPB` = 11000, with reg 0x17 left at
    0c (`TGMODE` 0) and nothing written to `EXPR` and `EXPG`. What `EXPB`
    does with `TGMODE` 0 is not known; by the arithmetic of ["Exposure per
    colour"](exposure.md#exposure-per-colour-read-2026-12-07-tried-once-that-day) it would leave blue 3000 of the 14000 ticks, which fits no
    reading of the film's colours, so the register most likely serves the infrared lamp
    there: its on-time within the line, if the lamp hangs on the chip's
    output for the blue exposure. The driver's code does not say so: it
    switches infrared by bit 5 of reg 0x32 (`IRMASK` 0x32, 0x20; the modes
    with infrared set it, the others clear it) and never touches `EXPB`
    for it; the value comes from the settings file alone, in the modes
    without infrared too. The 135 has no such lamp.
  - A new key `ShutterReg` = 0x15, 0x10 (the driver of 2020 has no such
    key), and every mode sets bit 4 of reg 0x15. `CScan::StopScan` clears
    that bit after the stop register. What the bit switches is not known.
  - `Speed2` starts the front end with gain codes 1c, 1c, 1c and offsets 80
    (the 135: all 0) and sets bit 3 of reg 0x33.
  - Reg 0x3b, 0x3c per resolution: 00 01 at 1200, 3600 and 7200, 02 00 at
    600 (the 135: ff, and bits 6-7 of 0x3c cleared).
  - `Motor/Curve` 30, 2500, 180 (the 135: 30, 3000, 180), `MotorBackRatio`
    50 (80), `SDramRefreshTime` 0x0d.
- The 135i scans 7200 per inch across with the `Speed1` table: its modes
  include `Speed1` at 7200, and that table differs from the one in the 135's
  file by `SYSTEMCLOCK` alone (60, the 135's file says 40) and one absent
  write (reg 0x19). So the register set of `calibrate --sensor-speed 1` is
  one the vendor does use, on the 135i. The guide gives the 135 a hardware
  resolution of 3600 and the 135i 7200: whether the sensor of the 135 has
  the second row of pixels is still not known. (It has, by the trials of
  2026-12-07 and 08: ["Sensor speed 1 on the scanner"](sensor-rows.md#sensor-speed-1-on-the-scanner-2026-12-07-1930).)
- The guide: the 135i takes about 360 s for a strip at 3600 with infrared
  and 25 minutes at 7200, the 135 about 205 s at 3600; 7200 is offered on
  64-bit Windows only. Nothing in it about exposure or calibration.

Nothing here is a setting to copy to the 135 untried. Bit 4 of reg 0x15 could
be tried on it by reading alone, a single white line with motor power off, as
`calibrate --channel-exposure` is; it is not written. Reg 0x90 with `TGMODE`
0 is not worth a trial if it is the infrared lamp's.

## A recording sent again (written 2026-12-13, removed 2026-12-22)

Removed with the owner's kit `tools/collect135i` once the 135i had sequences of its own and the Scanner Tester
(`tools/tester/`); the code is in git history. What it did:

`optiscan/replay.py` sends a scanner what a `tools/usbtrace` recording of the vendor's program sent it and writes
what comes back into a log of the same format. It is the way to try the 135i from this driver before any sequence
for it exists: the kit for a 135i's owner (`tools/collect135i`) records the vendor's program through a cold start,
a scan at 1200 with infrared and the eject, and then has the replay send that recording to the same scanner, so
what goes out is what the vendor's program sent to that very unit minutes before. Tried on a stand-in scanner
only (`tests/test_replay.py`, the vendor's strip at 3600 from the 135 among the cases); not run on a scanner.

- Sent again, in order: register writes (wValue 0x83, 0x183), bulk set-ups (0x82), table uploads, the ends of
  buffer access and of a read (0x8c, 0x8d), register and GPIO reads, the reads of image data.
- Left out: the flash requests (wValue 0x8b, and 0x8a with an index other than the GPIO's), the interrupt
  endpoint, standard requests (the vendor clears the halts of its pipes when it closes).
- Time: each transfer follows the one before after the recorded gap (30 s at most). Reads of image data are made
  at once, the scanner paces them, as it did for the vendor.
- Before the first write every read that opens the recording has to come back as recorded; if not, the person
  is asked to put the holder as it was or to switch the scanner off and on, and nothing is written meanwhile.
- Reg 0x101 is the only reply acted on. Within a run of reads, a poll that returns what a later poll of the run
  recorded skips to that poll (the scanner is ahead); the last poll before a write waits, 40 s at most, for the
  recorded value (10 minutes when the holder bit differs: the person is told to put the holder in or take it
  out). If the value does not come and differs in bit 0 (motor), bit 3 (holder) or bit 5 (home), the replay
  stops and writes nothing more; other bits and all other registers are only counted.
- What a replay cannot show: whether the vendor's adaptive steps (the gain search of the calibration) would have
  taken another path on this run; the values are those of the recorded run.
- The model check of `optiscan/plustek/chip/usbio.py` was not used by the replay. Every other command refused a 135i then.

## The first recordings of a 135i (read 2026-12-17)

From an owner, made with the scanner tester 0.2 (issue 3): QuickScan Plus 2.8.8.1 on an Intel Mac, USB version 0702, one
strip of six frames. Five recordings, no USB error, the image data complete: the program opened and closed, 3600, "with
infrared" at 3600, 1200, the buttons. The logs are in `recordings/135i-schabert68`, the image data is not in the repository. Compared with
the vendor's strip at 3600 on the 135 (`usb-20261207-005531-full-strip-3600`). **[trace]**

- **There is no infrared in them.** Reg 0x32 bit 5 is never set in any recording. The pass called infrared has the
  registers of the plain one (only one gain code of the front end is one step off), the same 36219 lines in the same time
  and a visible-light picture. Whether the option was off in the program, or this version makes no infrared pass with it,
  the recording does not say. So nothing in ["How the 135i scans infrared"](infrared.md#how-the-135i-scans-infrared-read-2026-12-12) is confirmed or refuted.
- The order of the work is that of the 135: wake, the two moves of the load, the gain and offset search on lines of 512
  and 5184 pixels, 128 dark lines (reg 0x03 = 20) and 128 white ones, the pass with reg 0x01 = 23 and 0x02 = 30, the move
  out. The load is made of the same two moves (FEEDL 6690, then 71490) and reg 0x101 goes through the same values.
- Registers of the pass at 3600 that differ, 135 -> 135i: 0x0b 4c -> 8c, 0x15 80 -> 90, 0x32 9d -> 95, 0x3b-0x3c ff 3f ->
  00 01, 0x87 63 -> ab, 0x90-0x92 00 00 00 -> 00 2a f8, 0xe1-0xf5 (addresses of the line buffers, for the longer line).
  0x15, 0x3b-0x3c and 0x90-0x92 are what the settings file says (the section of 2025). 0x2a-0x2b, 0x5e and 0xa5, 0xab
  differ too; 0x5e is the calibration's own result.
- A line is 5256 pixels (the 135: 5184), from the same first pixel: 72 more at the far end. At 1200 it is 1752 pixels and
  12073 lines. The gain and offset search still reads 5184. At 3600 as at 1200 the sensor runs with the `Speed2` table.
- The pass at 3600 takes 135 s, on the 135 203 s: 1.5 times faster with the same 36219 lines and the same `LPERIOD` of
  14000 ticks (regs 0x7d-0x7f). The clock explains it: reg 0x0b = 8c for 4c, `SYSTEMCLOCK` 60 for 40. So a line of the
  135i is exposed for 3.7 ms, of the 135 for 5.6 ms. The pass at 1200 takes 45 s.
- The front end starts from offsets 80 and gain codes 1c, as the settings say, and ended at gain codes 2b, 1f, 23 (the
  135 of the author: 2f, 25, 2b).
- The buttons send the bytes of the 135: 44 eject, 20, 40 and 04 the three film buttons, 08 a holder put in.

Not recorded: infrared, 7200, the panorama holder. They are in the recordings of the next section.

## Recordings of a 135i with VueScan (read 2026-12-18)

From a second owner (issue 5), made with the scanner tester 0.4.1 and 0.4.3: VueScan 9.8.60 on Windows, recorded with
USBPcap, USB version 0702. 33 recordings in two sittings, no USB error. The first sitting (21:15-22:46) left infrared on
by mistake for its later steps; the second (23:03-23:25) is clean and is the one read here unless a recording is named.
The logs are in `recordings/135i-alfonscarpio`, the image data is not in the repository. Read by agents and each claim checked again
by another; the infrared lines also by hand. **[trace]**

**Infrared** (`usb-20261217-230855-infrared` against `-230706-plain`, both 3600, one frame):

- **Infrared is read in the same pass as colour: whole lines alternate**, the infrared line first in each pair. This is
  the vendor's Toggle mode of ["How the 135i scans infrared"](infrared.md#how-the-135i-scans-infrared-read-2026-12-12). There is no pass of its own; the preview at 600 is in the
  same mode. The white lamp stays on (reg 0x03 = 30) and no GPIO is written.
- The holder moves at half the speed: the scan table is cut at 14000 ticks against 7000, STEPNO/FASTNO (0xa5, 0xab) 03
  against 06, `LPERIOD` 14000 in both. A pair of lines is one line of 3600; 10626 lines (5126 plain), 39.6 s (19.3 s).
- Registers of the pass that differ from the plain one: 0x0c 00 -> 01 (`CCDLMT`), 0x19 00 -> 08 (`CNT0_EN`), 0x32 95 ->
  bd (bit 5), 0xd1 0a -> 1a; the rest follows from the doubled lines and the window (LINCNT, MAXWD 0x29-0x2a, 0x2b,
  0x5e, the buffer addresses 0xe1-0xf7). The same in both: 0x03, 0x15 = 90, 0x23-0x24 = 00 0f, 0x90-0x92 = 00 2a f8,
  0x0b = 8c. So `TGW` stays 00 0f, not 00 01 as the vendor's file says for Toggle.
- Bit 5 of reg 0x32: VueScan writes bf shortly before every infrared pass, but in the first sitting passes started with
  0x32 = 8d or 95 (written back from a read) still gave infrared lines (`-212946`). 0x0c and 0x19 are always set
  together. Which of the three switches the light is not settled. After the pass VueScan writes 0x19 = 00 and 0x15 = 80.
- Calibration: one gain and offset search, aimed at the colour lines; 256 dark lines (lamp off, 0x19 = 00, 0x32 = 9d)
  and 256 white ones, 128 pairs each; two shading tables of 63192 bytes (5266 entries of 12 bytes) uploaded to two
  addresses (plain: one of 41640). No second calibration with its own gain search, as `CScanApi::StartScan` has for
  `IRMASK`: that is the separate infrared pass, which VueScan never used.
- The data: 16 bits, three channels, 5184 pixels (the whole line; plain is cropped to the frame, 3416). 10560 lines
  arrived of the 10626 asked (plain: all); why not is not known. The infrared line reads about 52700 in all three
  channels over the film whatever the picture (its correlation with the colour picture 0.18), 1300-2600 over the
  holder, with dips at dust; the chip's shading makes the three channels equal. Across, the infrared picture lies on
  the colour one within 0.05 %: no scaling of the kind `ReadIRScalingInfo` suggests is needed at least here.
- The colour lines of the infrared pass are about 1.13 times brighter than the plain pass at the same place; the
  cause is not known.

**Resolutions** (all with clock 0x0b = 8c, `LPERIOD` 14000, reg 0xa0 = 09; bytes = pixels x 6 x lines):

| Pass | DPISET | Pixels (from STRPIXEL) | Table cut-off | Sensor |
|---|---|---|---|---|
| preview 600 | 200 | 640 | 1166 | `Speed2`, 0x32 = 8d |
| 1200 | 400 | 1138 | 2333 | `Speed2`, 95 |
| 1800 | 600 | 1714 | 3500 | `Speed2`, 95 |
| 2400 | 1200 (3600 across) | 3428 | 4666 | `Speed2`, 95 |
| 3600 | 1200 | 3416 | 7000 | `Speed2`, 95 |
| 7200 | 1200 | 6830 | 14000 | `Speed1`, 15 |

- **7200 is the 135's sensor speed 1**: 0x32 bit 7 clear and 0x18, 0x52-0x57, 0x5a-0x5b, 0x70-0x73 exactly as
  `session.SPEED1`, twice the pixels across (a whole line 10512 = 2 x 5256), the two rows 4 lines of 7200 apart
  (computed from the picture), and the motor at half speed with `LPERIOD` unchanged. Our 135 does 7200 with one row
  and `LPERIOD` doubled. The whole-holder 7200 of the first sitting (`-215647-top`) also set 0x1d = 01 and ran 7.47 ms
  a line; what 0x1d does is not known. That recording lost 628 MB of image data in the capture (1245 reads logged
  with their 256-byte tail only), so USBPcap can drop data at this rate.
- VueScan's 2400 reads 3600 across and 2400 along; its scans are cropped to the frame across and along; its whole
  holder passes leave out the vendor's discarded lines (36025 lines at 3600 against QuickScan's 36219).

**Start, holder, panorama, buttons:**

- The load (6690 forward, 71490 back with MTRREV), the eject (3090 with BACKSCAN), the 0x101 trails and the button
  bytes (20, 40, 04, 44, 08) are those of QuickScan on the 135 and the first 135i. Buttons also show as cleared bits
  of reg 0x31 (idle f7).
- The start writes the register table once, without the pauses of the Mac driver, also into a chip already set up
  (PWRBIT set); no motor bit showed after it (what the motor sounded like is not known). It reads the flash and, after
  every image pass, writes a two-byte counter in it with wValue 0x8b (one bit cleared a pass, the next word when a
  word is used up). Our driver still never sends 0x8b.
- Before each pass VueScan calibrates at home, makes one forward move (table 55285..751, about 4990 half steps a
  second) and runs the pass with reg 0x02 = 30 and FEEDL 1, so the chip takes the holder home. It never moves back to
  a frame. A cancel ends the pass as a normal end does (0x8d, 01 = 22), and the chip brings the holder home.
- The panorama (a standard holder with its bars cut, two pictures at 1200): only wider windows inside the same range
  of about 10 in; no pass goes farther than the strip of six frames.
- Once a load failed (`-230338-open`): the home sensor did not clear on the first move and VueScan pushed the holder
  out by 3090 steps instead of the second move, as the Mac driver's rule has it.

Not settled: which of 0x0c, 0x19 and 0x32 bit 5 switches the infrared light; which shading table is for which line;
what the flash counter counts; the vendor's separate infrared pass and its scaling factors.

## The 135i recordings worked through (2026-12-18)

The questions the recordings of both owners could still answer, read by an agent with scripts (kept with its full
notes in `local/notes/135i-stageA/`, not in the repository) and checked against every pass on record. **[trace]** **[mac]**

- **Line buffers**: regs 0xe0-0xf7 and 0xd0-0xd2 do not follow the window. They are a memory layout fixed per
  program and mode by the number S of 0x2000-byte banks for shading (vendor `CScan::SDRAMPreSetting`): banks 0-9
  motor tables, shading from bank 10 (0x10014000), then six line buffers; `first = 40 + 4 S`,
  `seg = (16384 - first) // 6`, pair k = `first + k seg`, 0xf8 = 05. S: 135 Mac driver 8; 135i Mac driver 32;
  VueScan plain 16; VueScan Toggle 32 with 0xd1 = 1a (the second table at bank 26, 0x10034000). Fits 539 of 539
  scan starts in 32 recordings.
- **MAXWD and BUFSEL** are the only two that follow the width: `MAXWD = 4 seg - 1 + pixels // 2` when the scan
  being prepared is above 2400 across, else `pixels // 4` (the 135's "pixels / 2 + 10871" is the first case);
  BUFSEL is the vendor's `SetBUFSEL` with FWDSTEP 0 (84 of 84 passes with the motor).
- **Motor tables**: every scan table is `motor_tables.curve_table(266, fast=False, curve=(30, 2500, 180),
  slowest_period=P)`, the tick the integer 266 ns (16000 / 60 cut); the fast tables 58823..800 and 55285..751 are
  the same curve with `back_ratio=50` and twice the tick (500, 532). The 55285..751 table is the Mac driver's too.
  Fast moves top out at 5000 half steps a second (the 135: 4800).
- **Toggle shading**: both tables of 63192 bytes are rebuilt exactly by `optiscan/plustek/chip/shading.py` as it is, from the
  even lines (infrared) with targets 0xf000 x 3 into the first table (reg 0xd0) and the odd lines (colour) with
  0x16000 x 3 into the second (0xd1); the other assignment fails. Three calibrations checked. White lines before
  gain: infrared 49649, 35596, 41955, colour 50359, 51519, 50800 (R, G, B) at the same front-end gains.
- **Channel rows**: one order in every mode and both programs, plain and Toggle: R lies 24 x dpi / 7200 lines
  after G, B as many before (2, 4, 6, 8, 12 at 600-3600; 24.5 at 7200; in Toggle in pairs): the 135's
  `frames.SHIFT`. Reg 0x32 bit 3 has nothing to do with it.
- **End of a Toggle pass**: VueScan reads whole requests without polling until it has about LINCNT - 80 lines
  (27 of 29 passes; two read one request more), then sends 0x8d while the chip is still scanning (0x101 = a5);
  plain passes read exactly LINCNT. Rule for ours: LINCNT = 2 x pairs + 80, read 2 x pairs lines, then 0x8d and the
  closing writes (0x03 30 then 20, 0x01 = 22, 0x15 = 80, 0x02 = 30, 0x19 = 00; never the 0x8b), no wait for SCANFSH.
- **What switches the infrared**: 0x0c = 01 with 0x19 = 08 (and 0xd1 = 1a) predicts alternating lines in 33 of 33
  passes that can be judged; the value written to 0x32 does not. The chip drives reg 0x32 bit 5 itself when
  `CNT0_EN` (0x19 bit 3) is set: with it clear the read bit equals the written one in 6831 of 6831 reads, with it
  set the bit reads 0 or 1 whatever was written. So bit 5 (`IRMASK`) is the light, as in the Mac driver's separate
  infrared pass; `CNT0_EN` is the line counter that flips it; `CCDLMT` = 1 makes a cycle of two lines and picks
  the shading table per line. The first line after the scan starts is always infrared.
- **Why Toggle is twice as slow**: an infrared line and a colour line each take one whole `LPERIOD` (14000 ticks,
  3.733 ms); nothing is set per line type. A pair is two periods and the motor covers one line of 3600 in it.

Not on record: whether the white lamp is dark during an infrared line (0x03 stays 30; the colour lines of a Toggle
pass are 1.13 times brighter than a plain pass, which hints that the lights overlap); a separate infrared pass
(bit 5 held, `CNT0_EN` clear, lamp off), known from the Mac driver only; whether the chip gives the last 80 lines (it does: the next section).

## The second recordings of the first 135i owner (read 2026-12-18)

A second run of the owner of issue 3 with the scanner tester 0.4.1: QuickScan Plus 2.8.8.2 (the first run: 2.8.8.1) on
the same Intel Mac, no USB error in any recording. Read from the logs alone: the image data (4 GB) were not fetched. The
logs are in `recordings/135i-schabert68/run2`. **[trace]**

- **The vendor's Mac program scans infrared as Toggle**, the way VueScan does: reg 0x0c = 01, 0x19 = 08, 0xd1 = 1a, and
  0x32 written bd (the plain pass: 95). One pass of `LINCNT` 72398 lines of 5256 pixels in 270.2 s, 3.732 ms a line:
  twice the plain pass (36219 lines in 135.1 s), as the section above says of VueScan. So both programs make the infrared
  scan by alternating lines; a separate infrared pass (bit 5 held, `CNT0_EN` clear), which the reading of the Mac driver
  promised, is on record nowhere.
- **The chip gives the pass to its last line**: the program read exactly `LINCNT` lines, 2283143328 bytes, where VueScan
  stopped about 80 short. `LINCNT` here is 2 x 36219 - 40.
- Before the Toggle pass the two calibration reads are twice as long: 2 and 256 lines for 1 and 128.
- The plain pass at 3600 and the pass at 1200 (12073 lines of 1752 pixels, 44.9 s, 0x32 = 9d) repeat the first run.
- **1800 dpi** is recorded for the first time, started by a button of the scanner: 18110 lines of 2628 pixels in 67.5 s
  (0x32 = 95). The other button scan is the one at 1200.
- The buttons recording holds five signals: Eject, Positive, Negative, Custom, the power button.

Not recorded again: the panorama holder (the step was skipped). Not looked at: the picture data, the calibration lines,
the closing writes of the Toggle pass one by one, the bytes of the buttons.

## The second recordings of the second 135i owner (read 2026-12-19)

Three archives from the owner of issue 5 (tester 0.5.1, Windows, USBPcap, no USB error in any recording), unpacked with
their image data into `local/owners/135i-alfonscarpio/run2` (the logs: `recordings/135i-alfonscarpio/run2`): VueScan
9.8.60 (a scan at 3600, a preview with infrared, a frame at 1200 with two exposures), the same frame with infrared at two infrared exposures,
and **Plustek's QuickScan Plus on Windows**, the vendor's program there for the first time (open and close, 7200,
600-1800-2400, a cut-up holder as a panorama, an empty holder, a cancelled scan). Read with scripts from the logs and,
for the exposures, from the picture data. **[trace]**

- **A longer exposure is a longer line period, and our code already makes it as VueScan does.** The frame at 1200 was
  scanned twice with no calibration between (`-082822-lock`; the owner set 1.781 and 3.6 in the program). The second
  pass differs from the first in `LPERIOD` 14000 -> 42000 (regs 0x7e-0x7f), regs 0x90-0x92 11000 -> 33000, `STEPNO` and
  `FASTNO` 23 -> 06 with the scan table cut at 7000 ticks instead of 2333, and `BUFSEL` 0d -> 03; nothing else but the
  port of the front end (0x51, 0x5e), and the gains were not searched again. The pass took 19.0 s for 6.4 s. These are
  byte for byte what `scan.pass_registers`, `scan.channel_period` and `scan.scan_table` make for exposure 3 at 1200 on
  the 135i's shape (`tests/models/test_135i.py`, `ALongerExposureOnRecord`, local). So regs 0x90-0x92 stay at 11/14 of the
  line period, whatever they are, and 0x8a-0x8f stay zero.
- **The light follows the line period**: over the middle of the frame the median of green went 9053 -> 26280 (x 2.90)
  and of blue 6348 -> 17811 (x 2.81); red, 22408 before, clipped in 53 % of the pixels. It is the only pass of a 135i
  on record with a period other than 14000. VueScan made x 3 of the owner's 1.781 -> 3.6; how it rounds is not known.
- **VueScan's infrared exposure is not a scanner setting.** The Toggle frame at 1200 with the infrared exposure 1 and
  then 2 (`-094814-lock`): the two passes differ only in the value written to reg 0x32 (bd, b5: bit 3, which the row
  order does not follow, and bit 5 is the chip's own in Toggle) and in the front end's port; both took 14.1 s, and the
  infrared lines read 52869 and 52921 (median, red), the colour lines 22031 and 22020. Whatever the setting does, it
  is done in the program.
- **The preview with infrared** (600, `-082425-irpreview`) is the Toggle pass again: 0x0c = 01, 0x19 = 08, 0xd1 = 1a,
  2178 lines of the whole line. Nothing new.
- **QuickScan Plus on Windows sends what VueScan sends there**, not what its Mac version sends: a whole holder is
  10.007 lines a dpi (6005, 12009, 18013, 24017, 36025 and 72053 lines at 600, 1200, 1800, 2400, 3600 and 7200; the
  Mac program: 12073, 18110, 36219), of 5256 pixels (10512 at 7200). Against its pass at 3600 the others change only:
  2400 the line count, `BUFSEL` and the step count (0b); 1800 and 1200 also `DPISET` (600, 400), `MAXWD` and the
  steps (12, 23); 600 also 0x32 = 8d, 0x3b-0x3c = 02 00 and steps 75. The table of ["Recordings of a 135i with VueScan"](#recordings-of-a-135i-with-vuescan-read-2026-12-18)
  holds for the vendor's program as it stands.
- **The vendor's 7200** is sensor speed 1 as VueScan's: 0x32 = 15, 0x18 = 10, 0x52-0x57, 0x5a-0x5b and 0x70-0x73 as
  `session.SPEED1`, **0x1d = 01**, `LPERIOD` still 14000 and steps 02: 72053 lines in 537.9 s, 7.47 ms a line, twice
  the line period. So 0x1d = 01 goes with a line of two periods in both programs' whole-holder 7200. The program read
  the pass to its last line; the capture lost 0.8 GB of it again (1585 of 9007 reads logged with their tail only).
- **A cancelled scan ends as a whole one** (`-094146-cancel`, 3600, stopped after 15104 of 36025 lines, 0x101 = a5):
  0x8d, 0x03 = 30 then 20, 0x01 = 22, 0x3a = 00, 0x15 = 80, 0x02 = 30, 0x36 = fc, 0x33 = 0e, 0x03 = 10 then 00, the
  flash counter, 0x32 = 99: the same requests in the same order as after the last line of the empty-holder scan. The
  chip then takes the holder home by itself: 0x100 read 77 for 3.2 s, then f3 and f0, with 0x101 = e8. The program
  sends no move. This is the stop in a pass that was missing from the vendor's side.
- **The flash counter is the vendor's own**: QuickScan writes the two bytes with wValue 0x8b after every pass as
  VueScan does, a cancelled pass too, one bit cleared a pass (fe, f8, e0, c0, 80, 00 over the sitting, then the next
  word, address b2 -> b4, as feff). A count of scans. Our driver still never sends it.
- **An empty holder and a holder with its bars cut** are scanned as any other: the same calibration and pass at 1200,
  12009 lines; the program does not look for film and cut the long picture into six frames. Opening the program on a
  scanner already started writes no table: it loads the holder (6690 forward, 71490 back) and waits.

Not in these archives: a preview with infrared by QuickScan Plus; any of this from the vendor's Mac program, the one our
sequences follow (7200, 600, 2400, a cancel, an empty holder are on record from Windows programs only).

## The 135i's own sequences (written 2026-12-19)

**On an owner's scanner** (2026-12-20, Scanner Tester 0.6.1; `recordings/135i-schabert68/run4`): whole scans at 1200
(12073 lines, pass 45.1 s, way home 15.3 s) and 3600 (36219 lines, 135.2 s, 15.3 s), then the quit and the eject (0.88 s
each). The load took the holder in 3 times of 5; twice reg 0x101 read f8 for f0 after the way in (the holder still on the
home sensor), as in "Two loads that failed" (["Holder load"](session.md#holder-load)); cause not known. The scan with infrared came as far as the white lines (infrared
48300, 34100, 37900; colour 50800, 51300, 51500) and gave up there: reg 0x100 read f1 and 0x101 dd 0.5 ms after the scan bit was
cleared, where the recording has f0. It now waits for the chip (`Scan._white_lines_end`). A scan given up there leaves the
holder inside; `start.BringOut135i` (`out`) is written for it, for a scanner switched off and on with the holder in it (gpio
01, reg 0x101 = 48, 0x32 = c6). It brought the holder out there on 2026-12-21 (below).

**A stop in a pass of a 135i** (written 2026-12-20; ran on the first owner's scanner on 2026-12-21, at line 3728 of a whole
scan and twice in a preview, the holder home each time; `of135i.Run.scan`, `cancelled` and `stop_at`).
Three recordings of QuickScan on Windows have one (`recordings/135i-alfonscarpio`, `*-cancel.log`). After it ends the
read (0x8d) the program sends what it sends after a last line; reg 0x02 keeps AGOHOME and the chip brings the holder home:
reg 0x101 a5, 81, then e8 once it is there (f8 after a whole pass: "scan finished" stays clear), reg 0x32 = 95. Our end of a
whole pass, sent early (`Scan._cancelled_home`), leaves every register at the recorded value; the order differs as the Windows
program's does from the Mac's. In two of them the program was then closed: the quit is the one after a whole scan, reg
0x101 reading e8, c9, e9, e8 (`quit.Quit135i`, `cut`), and writes the same up to the end of its move. The stage is "scan stopped":
the quit starts from it, the eject by analogy, and with the step `again` the next scan ("A second scan in a session" below).
Not on record, and so not done: a stop before a sixth of an inch of the pass (a 135 whose holder had not left the home sensor
read c8). A wish to stop waits for it, in the vendor's scans (`of135i.CUT_FROM_DPI`: 600 lines at 3600) and in the editor's
passes (`Driver135i._may_stop`, 50 lines at 300). The scan with infrared is stopped the same way, which no recording shows. In
the editor's passes (`framescan`) a preview or a frame that stays is ended by a short pass home; on the owner's scanner that
left reg 0x101 = f8 and 0x32 = 95, the stage "after scan". A backward pass that itself runs home (0x02 = 34) is not ended early
on a 135i: the stop is taken up when the holder is there.

The vendor's sequences for a 135i, written next to the 135's from the recordings of the first owner (QuickScan Plus
2.8.8.1 and 2.8.8.2, the same scanner, 2026-12-17 and 2026-12-18) and replayed against them transfer for transfer
(`tests/models/test_135i.py`; the logs are in `recordings/135i-schabert68`; what needs their image data is skipped where
`local/owners` is absent). What was added on 2026-12-22 (later scans, the load after an eject, the other resolutions) is in
`tests/models/test_135i_second.py`, against all three owners' logs. What has run on a real 135i: ["Everything on an owner's 135i"](#everything-on-an-owners-135i-2026-12-21-scanner-tester-080-hw)
below, and the table in `docs/plan.md`, item 3. **[trace]**

What a model is sent differently sits in two places: `models.Profile` (start-up table, reg 0x13, the fast table of
the start-up clock) and `session.Shape` (everything from the scan request on). The 135's values are the defaults and
its trace tests pass unchanged.

- **Cold start** (`start.ColdStart135i`; two recordings from power-on, both with no holder at the slot). The driver
  reads the gpio (00), reg 0x37 (15) and reg 0x101 (40), and 0.85 s later writes the start-up table once: the 135's
  with reg 0x35 = fb, 0x37 = 15, 0x3b = 00, 0x3c = 00, no reset write (reg 0x0e) before it, and reg 0x13 = 0d at the
  end of the access (the file's `SDRAMRefreshTime`; the 135: 0f). Then lamp off, the front end (the 135's values), the
  standby bit pulsed with no pause, the two sensors read as on the 135 (reg 0x101 d8 with the home sensor selected,
  d0 with the loader's), the interrupt bit of reg 0x32. No second pass of the table and no move. Reg 0x32 reads 03,
  05, 03 where the 135 reads 9b, 99, 9b: bits 7, 4 and 3 are clear on a 135i from power-on.
- Reg 0x37 is written back as it was read (see "The start of a scanner the program had closed on" below). Regs
  0x01 and 0x03, which the 135's check reads, are on no recording of a 135i. Our own reads of the first owner's scanner
  just switched on (every one of 2026-12-19 to 21) give reg 0x01 = 00 and 0x33 = 06; the start writes 22 and 8e there, so
  the two tell a scanner that was never started whatever reg 0x101 reads (`of135i.NEVER_STARTED`). **[hw]**
- **With a holder at the slot of a scanner just switched on** (reg 0x101 = 48) QuickScan Plus is on no recording. VueScan is,
  on the second unit (`usb-20261217-230338-open.log`, read 2026-12-22, 35.29 s; reg 0x100 = f0, 0x37 = 15): the start-up
  table, then the start-up move as from a holder left at the slot, reg 0x101 = d8, d9, f9, f8, 1.60 s, reg 0x32 = 1f.
  `start.BringOut135i` (the step `out`) writes the same in the same order; that program writes besides 21 to reg 0x37, 0f to
  0x13 and 10 before 00 to 0x03, and leaves out regs 0x114 and 0x115. It ran on the first owner's scanner once (2026-12-21:
  48 and reg 0x32 = c6 before, f8 and 1f after). **[trace, hw]**
- **A byte 08 can wait with nobody at the slot**: in that recording it came at 36.988 s, 4 ms after the last write of the
  start, and the load it set off at 37.5 s missed the holder (f8 after the way in). In our logs of the first owner's
  scanner (2026-12-19 to 21) 19 loads went by a byte that was already waiting, 6 of them missed by the rollers; 6 by a byte
  that came 1.75 to 15.7 s after the wait began, none missed. Few enough to be chance. `of135i.Run.load` now drops what
  waits and asks for a holder that already stands there to be taken out and pushed in again.
- **Load** (`load.Load135i`; two recordings after a start with no holder, one from power-on and one warm). 509 ms after
  the byte 08: the 135's two moves, 6690 half steps in (1.60 and 1.61 s, reg 0x101 d9, d1, f1, f0) and back to the
  home sensor (1.03 and 1.15 s; d1, d9, d8), with reg 0x32 read 07 for the 135's 9f. The registers of the way back
  go with reg 0x1c first, the four writes after the load are sent twice with reads of regs 0x31 (f7), 0x100 (f0) and
  0x101 (d8) between, and reg 0x32 = 05 is written last.
- **The fast table** of every move with the start-up clock is 58823 ... 800: `curve_table(500, fast=True,
  curve=(30, 2500, 180), back_ratio=50)`, six uploads of the first recording equal to the byte; with the scan clock
  55285 ... 751 (tick 532).
- **Quit with no scan made** (`quit.Quit135i`): the 135's quit with reg 0x32 read 05 (03 with no holder), the move of
  3090 half steps out in 0.88 s; with no holder ever pushed in the same writes without the move.
- **The session at 3600** (`session.after_load(cal, models.OF135I)`): scan request, the five front-end shots, 128
  dark and 128 white lines, the pass of 36219 lines, the return and the quit are the 135's transfers in the 135's
  order, with these values of the 135i (`session.SHAPES`), and both recordings of a plain pass come out of it
  transfer for transfer:
  - the scan-mode table with reg 0x0b = 8c, 0x15 = 90, 0x3b-0x3c = 00 01, 0x90-0x92 = 00 2a f8, reg 0x1c written
    first; the second end-of-access value 0e (the 135: 0c);
  - the front end reset to gain codes 1c and offsets 80; reg 0x32 = 95 (and 97 with the loader's sensor);
  - regs 0xd0-0xf8 for 32 banks of shading (`session.buffer_layout(32)`; 8 gives the 135's block);
  - `MAXWD` 10807 + pixels / 2 in each shot; the shading lines and the pass 5256 pixels wide (reg 0x87 = ab), the
    front-end shots 512 and 5184 as on the 135;
  - reg 0x1d = 01 for the dark and the white lines; regs 0xa5 and 0xab 04 for the white lines and 06 for the pass
    (the 135: 05 and 03); reg 0x2b = 1f for both;
  - the shading table 64072 bytes announced, sent as 64000 and 512; image reads of 16 lines of 31536 bytes;
  - the scan table `curve_table(266, fast=False, curve=(30, 2500, 180), slowest_period=7000)`;
  - after the last read reg 0x01 = 22 is written before the bulk reset (1.8 s before it in the recording of
    2026-12-18); 0.8 s after the scan bit is cleared, the holder still on its way home, reg 0x3a = 00 and reg
    0x15 = 80 (the shutter bit cleared) before reg 0x02 = 30, and reg 0x03 = 00 after the four writes that follow
    a move.
- **The scan that measures and drives** (`calibrate.FrontEnd` and `scan.Scan` given a 135i, 2026-12-19): the 135's
  classes on `session.shape(model)`, with the levels of the 135i's file (`LINEGAIN` 0xd600, `PIXELGAIN` 0x14000,
  0x14800, 0x15600). Both recordings of a plain scan are replayed with every read and pause, from the first read
  of the request to the holder at home (`tests/models/test_135i.py`, `ScanMatchesRecordings`); the logs have no image
  data, so the lines are the test's own and the front-end codes are let through. A 135i is given the vendor's scan
  only: half steps, 3600, exposure 1, the vendor's levels; anything else raises before a transfer. What the
  recordings show beyond the table above:
  - five reads of reg 0x101 (d8) before the request, a pause of 9 to 16 ms after the first;
  - 69 and 125 ms between reg 0x03 = 30 and the read of reg 0x31: the program's own time, not a pause of ours;
  - after a shot the wait for reg 0x100 as on the 135 (f3, f1, f0 over 25 ms, one more read, 12 ms) in the second
    recording; in the first reg 0x100 reads f0 at once after every shot and the driver goes on with neither the
    second read nor the pause (`FrontEnd.settle`). The registers sent are the same in both; why the scanner
    counted on in one and not in the other is not known;
  - regs 0x7d-0x7f read back (00 36 b0) between the registers of the pass and its start;
  - the pass: 36219 lines in 135 s (a line of 14000 ticks of 266 ns), read in 57 ms pieces;
  - the end: the program sent it 3 and 7 s after the last data (the holder was already coming back: reg 0x101 =
    f5 at the bulk reset), ours follows the data at once as on a 135. The program does not wait for the holder: it
    writes the registers above with reg 0x101 = f1 (motor on, lamp off, the loader's sensor clear) and then only
    watches as it does when idle, regs 0x31 and 0x100 every 0.9 s and reg 0x101 (f8) once reg 0x100 reads f0.
    `Scan._return_135i` does the same and stops the motor if the holder is not home 25 s after the last data; it
    was home after 15.0 and 15.6 s (the 135: 15.4).
- **Quit after a scan** (`quit.Quit135i(after_scan=True)`; both recordings): reg 0x101 reads f8, reg 0x32 reads 95
  both times, the move goes with the 135's short register line (regs 0x02, 0xae, 0xaf, 0x3d-0x3f) and the fast
  table of the scan clock, 0.88 s. In every quit with a move the last standby write comes 0.85 s after reg
  0x09 = 00.

- **The start of a scanner the program had closed on** (`start.ColdStart135i`, `start.start_kind_135i`; written
  2026-12-19). The vendor's program sends its start at every opening, whatever the scanner is in; eight of the
  eleven recordings begin on a scanner that was not switched off. Reg 0x37 is written back exactly as it was
  read (15, 35, 95, b5: bits 5 and 7 stay set after scans until the power goes). With no holder (reg 0x101 = d0,
  one recording) the transfers are those from power-on. With the holder left at the slot by the quit (reg 0x101
  = f8, seven recordings): reg 0x101 reads d8 after the table, reg 0x32 reads 1f and 1d, and the start-up move
  follows: reg 0x09 = 08, regs 0x02, 0xae, 0xaf, 0x3d-0x3f (6690 half steps), the fast table of the start-up
  clock twice, 1.60 s (d9, f9, f8), reg 0x09 = 00, reg 0x32 = 1f. Ours starts from these three states and no
  other; the driver's check (`of135i.stage`) also wants reg 0x31 as the quit leaves it (77 with the holder, 7f
  without), so that a scanner in an open session is never started again. This is the one place where a 135i is
  sent what a 135 must never get (["Safety"](session.md#safety): the start-up block to an initialised scanner).
- **The load after that start** (`load.Load135i(warm=True)`; three recordings): reg 0x101 = f8 and reg 0x32 = 1f
  before the moves, the registers of the way in are the long line of the way back (reg 0x1c first, `LPERIOD`
  30000, `EXPR`-`EXPB` zero), and after the four writes that follow the load the program only reads regs 0x31,
  0x100, 0x101. In seven other recordings (the program opened by a button of the scanner, or with infrared set)
  it wrote a whole register table with the way in and the lamp came on with the load (reg 0x101 = dc), the
  135's "lamp on with the load". All seven are in a session with no scan in it yet, two of them right after an eject
  (`180701-buttons` 87.5 s, `173132-buttons` 54.0 s). That form is not written: the eject of a holder just loaded leaves
  reg 0x101 = f8 and 0x32 = 1f, from where the warm load goes.
- **1200 dpi** (`session.shape(model, 1200)`, `scan.Scan(dpi=1200)`; two recordings of a first scan of a
  session, the same to the byte): a line of 1752 pixels (regs 0x2c-0x2d = 400; the window regs stay) and 12073
  lines in 45 s; `MAXWD` 10807 + pixels / 4 in every shot; reg 0x1d = 00 for the still lines; regs 0xa5, 0xab =
  23 and reg 0x2b = 14 for the pass, which `scan.step_count` and `scan.buffer_select` give from the scan table
  (step period 2333, the holder three times as fast), as they give 06 and 1f at 3600; 0b and 0d for the white
  lines. The shading table is 21352 bytes announced. A read request asks for as many lines as fit 0x80000
  bytes: 49 (16 at 3600, on the 135 too). The replay with reads and pauses passes on both.
- **The other resolutions** (`session._DPIS_135I`, written 2026-12-22; 7200 is behind the step `ultra` besides; none of 600,
  1800, 2400 and 7200 was sent to a scanner; since then 7200 ran whole, 2026-12-22: ["The second run"](#the-second-run-of-our-driver-on-that-135i-2026-12-22-scanner-tester-0100-hw)). The third owner's `ladder` (600, then 1800 and 2400 as later scans) and `top`
  (`recordings/135i-jlwilliamsomaha`) are replayed with their reads and pauses. `MAXWD` = 10807 + pixels / 4 up to 1800,
  pixels / 2 above. At 600 regs 0x3b-0x3c are 02 00.

  | dpi | pixels | lines | step period | regs 0xa5, 0xab | reg 0x2b | lines a read | pass |
  |---|---|---|---|---|---|---|---|
  | 600 | 876 | 6037 | 1166 | 75 | 10 | 99 | 22.6 s |
  | 1200 | 1752 | 12073 | 2333 | 23 | 14 | 49 | 45 s |
  | 1800 | 2628 | 18110 | 3500 | 12 | 18 | 33 | 67.6 s |
  | 2400 | 5256 | 24146 | 4666 | 0b | 27 | 16 | 90.1 s |
  | 3600 | 5256 | 36219 | 7000 | 06 | 1f | 16 | 135 s |
  | 7200 | 10512 | 72441 | 28000 | 02 | 2f | 8 | 540.8 s |

- **7200** (`163231-top`; the second unit has it twice, `215647-top` and `091429-top`): both rows of the sensor, a line over two
  line periods, reg 0x1d = 01 (02 for the still lines), 4 lines more than the lower resolutions' rule gives, 4 568 998 752 bytes.
  One shading table serves both rows, sent to the place it has at 3600: 128144 bytes announced, sent as 128000 and 512.
- **The eject by the button** (`quit.Quit135i(standby=False)`; one recording): 0.5 s after the byte 44 the
  sensors and the move of the quit (3090 half steps, 0.88 s), without the two lamp-off writes before them and
  the standby after; the program then waits for the next holder. There the lamp was on (reg 0x101 dc, dd, fd,
  fc) and the register line of the move carried `EXPB` of an earlier scan (regs 0x91-0x92 = 2a f8); ours sends
  the quit's line (zeros) and takes the status with the lamp on or off.
- **A second scan in a session** (`session.later`, `after_pass=True` of `calibrate.FrontEnd`, `scan.Scan` and
  `toggle.ToggleScan`; written 2026-12-22 behind the step `again`; sent to no scanner; the plain scan ran that day, after a whole and after a
  stopped one: ["The second run"](#the-second-run-of-our-driver-on-that-135i-2026-12-22-scanner-tester-0100-hw)) calibrates anew and differs from a
  first one in two things. The scan-mode table goes in rising order, regs 0x90-0x92, 0x03, 0x31, 0x88 and 0x89 last and regs
  0x8a-0x8f not at all. Reg 0x2b of the shots before the white lines is reckoned for 8 lines where a first scan has 1; an
  earlier reading here took it for what the last scan had left. Reg 0x101 reads f8 before it and dc after the reset of the front end.
  - Replayed with reads and pauses (`tests/models/test_135i_second.py`): 1800 and 2400 of the third owner (`171152-ladder`,
    requests at 166.3 and 405.7 s), 1800 of the first (`190625-buttons`, 115.5 s), the scan with infrared on 5184 pixels of
    the third (`164515-bw`, 416.3 s, a pass of 270.3 s).
  - **After a scan that was stopped** it is the same from reg 0x101 = e8. One recording has it, VueScan on the second unit
    (`215104-plain`, 28.03 s); it is compared by the order of its writes, since that program groups and polls otherwise.
  - The vendor's program also makes a pass again with no new calibration (five times on the third unit, more on the
    second). Not written: it would save the 2 s of the calibration (166.3 to 168.2 s in that ladder).
- **Reg 0x32 after a scan** follows its resolution: 95 at 1200 to 3600 and after the scan with infrared, 8d at 600, 15 at
  7200 (the home sensor selected; 97, 8f, 17 with the loader's). The quit takes each (`163231-top`; `082425-irpreview` for a
  stopped scan at 600, from e8).
- **The load after a scan and its eject** (`load.Reload135i`, the step `reload`; written 2026-12-22, sent to no scanner; it ran that day:
  ["The second run"](#the-second-run-of-our-driver-on-that-135i-2026-12-22-scanner-tester-0100-hw)). Four
  recordings of the second unit: QuickScan's `093954-empty` 6.21 s, `094146-cancel` 5.82 s and `093142-panorama` 7.49 s,
  VueScan's `221505-panorama` 92.2 s, the last two after a stopped scan. The eject leaves reg 0x32 = 9f. The load writes 9d,
  both moves with the long register line (`LPERIOD` 14000, regs 0x91-0x92 = 2a f8) and the fast table of the scan clock
  (55285 ... 751), in 1.61 s, back 1.15 s; reg 0x101 = f8, d9, d1, f1, f0, d1, d9, d8, or e8, c9, c1, e1, e0, c1, c9, c8 after
  a stopped scan; reg 0x32 is then 95 again (8d after 600). The scan that follows has the table of a first scan and reg 0x2b of
  a later one (`FrontEnd.loaded_again`; `093954-empty` 15.0 s, `094146-cancel` 11.8 s).
  - After a scan at 7200 the eject leaves reg 0x32 = 1f, as in a session with no scan. No recording loads from there; it is told
    by regs 0x7d-0x7f (0036b0 where 007530 stands otherwise), and the load is refused: the quit, then a start.

**From the command line** (`optiscan/plustek/model135i/of135i.py`, written 2026-12-19, first sent to an owner's scanner the same day). With
a 135i on USB `python -m optiscan` routes every command but `status` there:

- `stage` reads the gpio and regs 0x37, 0x31, 0x32, 0x100, 0x101 (and writes down regs 0x01, 0x02, 0x03, 0x09,
  0x33, 0x7d-0x7f, which no recording reads there) and names where the scanner stands: cold, "cold, holder", "brought out",
  warm, "warm, holder", started, "started, holder in" (the holder pushed in after a start from power-on and not yet
  loaded), "started, holder", "started, holder out", "not taken in", loaded, "after scan", "scan stopped", ejected, or
  other with the reason.
- `start`, `load`, `scan` (`--dpi` 600, 1200, 1800, 2400, 3600 or 7200, `--infrared` at 3600; then `quit` unless `--keep`),
  `infrared`, `eject`, `quit`, `out`, `session`: each is sent only from a stage a recording has it start from, and only if
  the step is allowed for the model. `of135i.steps_needed` says which steps a request takes: `again` besides from "after
  scan" and "scan stopped", `reload` for a load from ejected, `ultra` above 3600.
- **The gate** (`models.step_allowed`, `usbio.UsbIo.step`): a model that is not writable as a whole takes a
  step when it is in `models.PROVEN` for the model (after an owner's archive shows it ran) or the build names
  it in the environment (`OPTISCAN_TRIAL=start,load`: a trial build, one new kind of risk a build). `PROVEN` holds
  what ran on an owner's 135i and 8200i since 2026-12-22. The transport refuses every write to a 135i outside a named and allowed step.
- **The log of a run** (`optiscan/core/runlog.py`): every transfer of a step, the reads of the state before and after
  it included, goes to `usb-<time>-<step>.log` in the run's directory in the format of the usbtrace recordings
  (table uploads in `.log.bulk`, image reads by length, interrupt bytes, NOTE lines for the step, the stage and
  a transfer that failed), with `<step>.json` (states, the status trail, times, the reason of a stop) and for a
  scan `pass.raw`, `pass.json` and the calibration lines. That directory is the owner's archive of a trial;
  `tests/helpers/trace_io.py` reads the log as it reads a recording (`tests/models/test_of135i.py`).

**The 135's mechanics on a 135i** (written 2026-12-19 at the author's word: the two scanners move the holder the
same way, so the 135i is to make the same moves; ran on the first owner's scanner on 2026-12-21, ["Everything on an owner's
135i"](#everything-on-an-owners-135i-2026-12-21-scanner-tester-080-hw) below). The passes and moves of
`framescan.FramePasses` (the preview at 300 dpi from the home sensor that leaves the holder at the far end, the
frames from where it stands, forward or backward, each with its exposure, the move to a frame, the short pass that
brings the holder home) run on a 135i's numbers (`scan.Scan.own`, `session.Shape`):

- The calibration is the vendor's for a 135i (its front end, its lines of 5256 pixels) with our levels: gain
  codes for half of full scale, the table level the vendor's own (`scan.flat`: a 135i's white lines are below
  full scale already), divided by the exposure of a pass; dark lines once more at every longer exposure, with a
  135i's dark registers. A pass asked of an open run at an exposure without dark lines gets the straight line
  through the two nearest (`FramePasses._dark_for`).
- The scan table and the registers of a pass are the vendor's arithmetic (`scan.scan_table`, `pass_registers`)
  on a 135i's tick (266 ns), motor curve (30, 2500, 180) and pass registers. Regs 0x90-0x92, 11000 of the 14000
  ticks of the vendor's line, keep that share of a longer line (`scan.channel_period`); what they time is not
  known. The vendor's read-back of regs 0x7d-0x7f before the pass expects the line period written.
- A 135i's line period is 3.72 ms where the 135's is 5.6. At exposure 1 a line of 300 dpi would want 6450 half
  steps a second, more than the curve's 5000: refused (`scan_table`). The preview is made at exposure 1.5
  (`framescan.preview_exposure`), which gives the 135's step periods to within a tick; 22.5 s.
- Fast moves in the step of `optiscan/plustek/chip/moves.py` (eighth steps in the editor) with a table of 1024 periods by the
  vendor's arithmetic at the vendor's speed for a 135i (tick 532, back ratio 50: 5000 half steps a second, the
  135's vendor speed is 4800); `moves.percent` is not applied to a 135i.
- After a pass that comes home the vendor's writes for a 135i follow (`Scan._return_135i`: reg 0x3a, the shutter
  bit, the lamp off); the bit is set again before the next pass (reg 0x15 = 90, as the scan-mode table sets it).
  While an open run waits for the person the bit is cleared too (`FramePasses._rest`). Reg 0xa0 is written back
  to 09 after a return: the vendor's quit and eject do not write it and reckon their moves in half steps.
- One row of the sensor only, 300 and 3600 dpi: the passes over both rows (`widescan.py`) are not written for a 135i. At 7200
  there is the vendor's whole scan, and since 2026-12-28 frames by passes of our own on its line
  (["Frames at 7200 dpi"](#frames-at-7200-dpi-written-2026-12-28-on-no-scanner)).
- **In the editor** (`optiscan/plustek/model135i/driver135i.py`; `driver.Driver.connect` becomes it when the scanner is a 135i):
  the calls the editor makes on a 135, with the same results and files. Start, load, quit and eject are the
  vendor's steps above with their stage checks; Preview, the frames and the way home are these passes. The data
  goes on as lines of the 135's two rows (the first 5184 pixels, each twice) and is stored as 5184 pixels a line.
  Every call is behind the gate (steps `preview` and `frames` for the passes) and logged into `135i-logs` of the
  scans folder. A second run of passes with the holder home (another preview, frames after a way home) is calibrated as a later
  scan of the session and needs the step `again`; a load straight after an Eject needs `reload`; `out` brings out a holder the
  scanner was switched on with. Each has run on made-up scanners only. (The three steps ran on 2026-12-22 as commands of the Scanner
  Tester: ["The second run"](#the-second-run-of-our-driver-on-that-135i-2026-12-22-scanner-tester-0100-hw).) In a build without `again` and `reload` it goes as
  before: Eject, Connect, the holder in again.
- **What it is asked for** (`Driver135i.limits`): the frames at 3600 or 1800, no pass over the whole holder, exposure 8 at the
  longest; a pass planned longer is made at 8. At 300 dpi a pass at an exposure below 1.30 is made at 1.5: the steps up to
  speed go into one byte, and at 1.29 they are 256. What was changed is told in "notes" of the result, and each pass
  keeps the exposure planned under "asked". No exposure of ours above 2 has run on a 135i; VueScan's passes at 3 are on record.
  (Exposure 4 ran on 2026-12-22: ["The second run"](#the-second-run-of-our-driver-on-that-135i-2026-12-22-scanner-tester-0100-hw).)
- Where the pictures of the passes lie was taken from the 135 (`frames.PREVIEW_LATE`, `FAR_END_EARLY`, `PREVIEW_EARLY`) and is
  measured now for one run ("Where the pictures of a strip lie" below); the editor places the frames by the preview.

### The scan with infrared (Toggle), written 2026-12-19

`optiscan/plustek/model135i/toggle.py` (`ToggleScan`, a `scan.Scan` on `session.shape(model, toggle=True)`), `scan --infrared`
on a 135i, step `infrared` of the gate. Sends every transfer of the one recording of the Mac program that has it
(`usb-20261218-185333-infrared.log`), from the scan request to the holder at home, with its pauses
(`tests/models/test_135i.py`: `test_the_scan_with_infrared`); the quit that follows is the one after a plain scan. Ran on
the first owner's scanner on 2026-12-21: 72398 lines, 291 s with the way home. What differs from the plain scan at 3600:

- Mode table `0x0c = 01`, `0x19 = 08`, `0x32 = bf`; clock block of 64 buffers, `0xd0 = 0a`, `0xd1 = 1a`, no `0xd2`.
- Every still shot is two lines, an infrared and a colour one (6144 and 62208 bytes); the first shot is
  `00d=01, 00d=05, 00d=07` with no pause before it. `MAXWD` = 4 x 2681 - 1 + half the pixels.
- Dark lines: `003=20`, `019=00`, reg 0x32 read and written back with bit 5 clear (the infrared light off),
  0.1 s, 256 lines; a dark table at 0x10014000, reads of 0x100 and 0x101, a second at 0x10034000.
- White lines: `003=30`, `019=08`, reg 0x32 with bit 5 set, 256 lines; two final tables: the infrared (even)
  lines for a white of 0xf000, the colour (odd) lines for 0x16000.
- The pass: 72398 lines (2 x 36219 - 40), 270 s, `0xa5 = 0xab = 03`, `0x2b = 1b`. After the return: `003=00`,
  reg 0x32 bit 5 clear, `019=00`.
- Ours where the recording does not tell: the level of a two-line shot is the brighter of its two lines, pixel
  by pixel (the recording has no image data, so which line the vendor's program takes is not known). On the same scanner
  ours came to the program's gain codes, 2d, 22, 26 (2026-12-21 against `185333-infrared` 52.78 s), so the reading holds;
  the offsets of the pass are 07, 15, 09 against 14, 20, 16. **[hw]**
- As a later scan of a session it is written too, with `again` ("A second scan in a session"). Only at 3600: no recording has it
  at another resolution.
- Files (`of135i.Run.scan(infrared=True)`): `toggle.raw` the lines as they came; `pass.raw` and `infrared.raw`
  split from it by `picture/infrared.write_toggle` where numpy is there.

### An infrared pass of its own (written 2026-12-19, on no recording)

The author's word of 2026-12-19: infrared as a channel of its own, as fast as the dust allows; Toggle doubles a pass
at the colour's own speed and exposure, and the marks need no such resolution. No program on record makes the
vendor's separate pass (`NegativeIR`); what is here follows the reading of the Mac driver (["How the 135i scans
infrared"](infrared.md#how-the-135i-scans-infrared-read-2026-12-12): lamp off, reg 0x32 bit 5 set) and our own passes. Tested on the model of the scanner
(`tests/models/test_driver135i.py`, `AnInfraredPassOfItsOwn`); at 1800 it ran once on the first owner's scanner (2026-12-21, one
frame, forward; the round with its preview took 80.8 s). The other resolutions have not run. **[mac, hw]**

- **The pass** (`framescan.FramePasses`, a pass with `"infrared": True`, a 135i only): the lamp off (reg 0x03 = 20,
  also in the pass's own register lines: `Scan.lamp_line`), reg 0x32 read and written with bit 5 set, `CNT0_EN` and
  `CCDLMT` left clear, the status expected without the lamp bit; after the pass bit 5 is cleared. Forward or backward,
  from the home sensor, from a move or from where the holder stands, as any pass of the run.
- **Its resolution along is its own** (`"dpi"`: 400, 600, 900, 1200, 1800 or 3600, `framescan.INFRARED_DPIS`), in half
  steps below 3600; across it is always the whole line: `DPISET` is not touched, as in the vendor's 2400, which reads
  3600 across. Only the line count, the scan table, the step count and `BUFSEL` follow the resolution
  (`scan.pass_registers`), which is all that differs between the vendor's passes at 2400 and 3600.
- **Time is lines times the line period** (3.72 ms at exposure 1, whatever the colour's exposure is): the whole holder
  in 135 s at 3600, 67 s at 1800, 45 s at 1200, 34 s at 900, 22 s at 600, 15 s at 400; a frame of 5500 lines of 3600
  in 6.8 s at 1200. Toggle adds a whole colour pass at the colour's exposure: 135 s to a strip at exposure 1, a frame's
  93 s at exposure 3. Below 400 the holder would have to go faster than its curve (5000 half steps a second), and no
  line period under 14000 was ever sent.
- **Calibration**: no second gain search. With the lamp off after the dark lines, 128 lines more with bit 5 set, raw
  (`FramePasses._other_light`, the registers of the dark lines); the dark level is taken off them and the table of an
  infrared pass is made from them for a white of 0xf000 (`shading.PIXELGAIN_INFRARED`), uploaded before the pass and
  replaced by the colour's before the next colour pass. At the colour's gain codes the infrared white lines of an
  owner's Toggle calibration read 49649, 35596, 41955, so they fit the scale. The run takes these lines only when it
  is told to (`infrared=True`, or a pass of its first list asks; `Driver135i.infrared_separate` for the editor's run).
- **Files**: the pass goes through `Driver135i.strip_frames` as a frame does and is stored as `frame-N.raw` with
  `"infrared": true` and its `"dpi"` in `frame-N.json`, three channels as they came.
- **What resolution the dust needs**, reckoned on the one real frame (`local/scans/135i-ir-20261217`, Toggle at 3600):
  the infrared lines averaged k at a time along, the whole line kept across, one line's noise put back, the same
  thresholds (0.93, 0.97), against the 759 places found at 3600:

  | Along | Places found | Of their area | Extra places |
  |---|---|---|---|
  | 1800 | 86 % | 90 % | 22 |
  | 1200 | 78 % | 86 % | 7 |
  | 600 | 54 % | 68 % | 8 |

  Reduced across as well (the earlier reckoning) 1200 kept 57 % and 600 36 %: keeping the line whole costs no time and
  finds a third more. What is lost first are the faint specks, thinned out by the lines they are averaged with; looser
  thresholds find them again but mark hundreds of places that are not dust, on this arithmetic. A real pass has to
  settle it (trial T8).
- **How little light it needs**, on the same frame at 3600: the infrared lines given the noise of a line with a
  share f of the light and the gain to match, the same thresholds. f = 0.75: 98 % of the places, 77 to 140 extra
  ones; f = 0.5: 98 to 100 %, 176 to 686 extra; f = 0.25: 678 extra if all the noise is shot noise, the whole frame
  marked if it is the sensor's own. The chip's shortest line is about 0.74 of the vendor's (10400 of 14000 ticks)
  and none was ever sent, so a shorter exposure could save a quarter of the time at most and pays for it in false
  marks. **The infrared pass is made at exposure 1**, the vendor's line, whatever the colour's exposure; its time is
  set by its lines along alone.
- **In the editor** (`app/scanning/scanner.py`; Settings, General: "Infrared is taken in: Separate pass" and "Infrared
  resolution", `infrared_mode` and `infrared_dpi` of `editor.json`, `scanner.infrared_choice`): the resolutions offered
  are those of a scan, 3600 and 1800 (the author, 2026-12-19: no others; 7200 when both rows are written for a 135i);
  3600 is the default. `Station._infrared_dpi` tells the driver before the preview and before a run from the home
  sensor, so the calibration takes the infrared white lines; `framescan.from_where(..., infrared=dpi)` adds, after
  the last exposure of every run of frames, one pass over each frame by the infrared light, going the way the next
  exposure would ("infrared", "crossing", "pass_of_frame" -1: the live strip and the join of the colour passes leave
  it out). After the run `infrared_parts` makes of each such pass one value per pixel on the lines of the frame
  (`infrared.of_pass`: the channel rows put on one line by `frames.shift` of the pass's dpi, a backward pass turned
  round, every line held twice at 1800), `infrared_along` finds by the holder's bars how many lines it lies after
  the frame's colour part (`infrared.along_shift`; 0 when no bar is in the stretch), and `join_infrared` writes
  `infrared.raw` beside `pass.raw`, each frame at the lines its colour part was laid at. Frames added later without
  infrared keep the file (2026-12-22): the lines of a frame that has none are 65535, nothing in the light. The Dust window then
  reads it as it reads the file of a Toggle pass. Not
  for a preview of frames, ultra or half resolution. A strip opened by a preview made before the setting was
  switched on has no infrared white lines: its frames are scanned without infrared.
- **The crossings of a 135i** (found while this was tried on the model): `framescan.crossing_pass` plans its passes
  at 300 dpi at exposure 1, at which a 135i's holder cannot keep up, so any frame that needed a crossing was
  refused. `Driver135i._fitted` gives them the exposure of the preview (1.5).
- **Along** (2026-12-22): `infrared.along_shift` finds the holder's bars in the green of the colour as the scanner sent it,
  where green stands 12 lines after the picture's lines at 3600 (`frames.shift`). It is told so now (`green=12`); before, the
  infrared picture was laid 12 lines late.
- **By the dust** (2026-12-24, on alfonscarpio's scan, issue 5; not run on a scanner): a panorama holder has no bars between
  its frames, and `along_shift` left the infrared of four frames 126, 140, 118 and 103 lines of 3600 late (the colour read
  backward, the infrared forward). `infrared.dust_place` finds the place by the specks both show, each measured against how
  uneven the film is around it; the match must beat the best one elsewhere 2.5 times (2.8 to 60 on eight real frames of
  a 135i and an 8200i), and at least five separate places of the film must bear it out (28 and more on those frames). The first
  alone is not enough: with the infrared of another frame, looked for within 40 lines only, it was reached (2.96), and one
  speck beside one dark spot of the picture has no rival at all. Of such matches one in 208 passed both (2.52, 6.4 places: another frame's infrared, looked for
  within 40 lines), the others had 3.8 places at the most. The film drifts by up to 17 lines within a frame, so the lines follow a straight line, and from there the dust itself, measured every 200 lines on 400 (`_followed`): the holder
  moves unevenly, 4 to 7 lines to and fro within a frame of 3600 (tsaijack, issue 28). On seven real frames what was left along
  the film became less or stayed. `joins.infrared_place` asks it first, then again near the other frames' place, then the
  bars and edges (`infrared_along`, `infrared_across`); a frame the bars put more than 40 lines from its neighbours goes
  where they lie, of those whose infrared pass ran the same way against their first colour pass (`infrared_ways`: after one
  or three exposures it runs the other way and lies about 104 lines late, after two it does not). `infrared.json` says `"by": "dust"`.
  Marks with a speck under them went from 9-42 % to 90-100 %.
- **An infrared pass read too slowly** (sipkewoudstra, issue 37, 2026-12-24): the computer took the lines of the first of six backward
  infrared passes 2.4 s late, the holder turned back halfway in it, and the five passes after it each read the frame beyond their
  own. The bars look alike at every frame, so `along_shift` saw nothing. `joins.infrared_slipped` (2026-12-26, not run on a
  scanner) holds the part of a frame that does not lie by its own dust against the two frames beside it, up to 1000 lines off,
  and gives it to the one whose dust it shows at 12 places or more; a part that then shows nobody's dust is removed, and the scan
  says which frames to scan again. On eight real frames of alfonscarpio their own infrared had 31 to 224 places, that of another
  frame no sure match at all. The slip made anew from four of them: 39 to 86 % of the marked area was false before, 1 to 3 % after,
  also with the parts 300 and 600 lines off. A run with too little dust in every frame still tells nothing. A slow pass
  forward kept its place (tsaijack, issue 26, one scan).
  - **What held the reads up** (measured 2026-12-27 on the model of a 135i that gives its lines at 8.4 MB/s in real time, the editor's
    Station over it, an M4 Pro with other work on it; two frames and their infrared): between two reads the thread that reads
    widens the lines (0.5 ms), writes and flushes them (0.1), draws them for the page (0.2), looks at the Eject button (0.3 at
    the most) and writes two lines into the log of the transfers (0.02): 1 ms of the 59 a read has. But now and then a write takes
    0.1 to 0.75 s, whatever its size, the log's 90 bytes as well as the 1 MB of lines: 14 gaps of up to 0.31 s in one pass with
    nothing else done on purpose, up to 1.16 s with another program writing without a pause. That is the picture of pass 13 above; that
    it was the cause there is a conclusion, not a measurement. Crops asked for by the page without a pause held nothing up.
  - **The lines are written behind the reading** (2026-12-27, `optiscan/core/behind.py`; run on models only, on no scanner): one more
    thread writes the files, counts, tells the page, and writes the log's lines of the pass. The reading waits 20 ms at the most
    for it, and not at all while it is behind. The longest gap with the same measurements: 26 ms with another program writing (1157
    before), 84 ms with every tenth write 0.5 s late (680 before). One gap of 0.37 s was left in another run, by the times of
    the log's lines at the first read of a pass: up to there the log is written as before.
    What is sent, its order and the looks at Stop and at the Eject button between the reads are the same. At the last lines of a
    pass all is waited for, so a disk that fills ends the pass it filled in; the next pass begins once they are written. With 128 MB
    waiting (7 s of an infrared pass, whose lines are kept twice as wide) the reading waits, and the scanner with it, as before.
    It does not help against work in the program that keeps Python to itself (0.15 s in a test made for it).
    The 135 goes the same way, also a whole pass by command (`scan`, `session`, `prescan`). The commands with a sink of their own
    (`_run_to_files` in `optiscan/__main__.py`), `of135i.py`, and the 8200i and 8300i write between the reads as before.
- **The first frame after a turn swings aside** on one owner's 135i (tsaijack, issue 26, 2026-12-24): scanned backward right after the
  preview the window's edges lie 42 to 50 pixels aside from line 700 to 2700 of the pass, both alike, are back by 3300, and
  the far bar is turned by half a degree; seen on ten strips, not when that frame is scanned forward. On schabert68's scanner the
  same run of six frames shows nothing of it (the edges stay within about 4 pixels over all of frame 6, one run). The infrared
  follows such a swing where there is dust enough; the picture is left as it is. Tried only with that swing put into real
  frames by hand: right on five of seven, on two with little dust the infrared stays on the straight line.
  - **The USB log of it** (tsaijack, 0.2.1, 2026-12-24; `journal/2026-12-24/135i-tsaijack-frame-6-log.md`): the pass that swung
    (frame 6 backward, 6084 lines, period 65792) had the registers and motor tables of its neighbours but for what follows
    from the exposure, and the forward pass of the same frame that did not swing had the same motor tables. It ran in
    its nominal time (106.8 s of 107.2), with some 5 MB at the most waiting in the scanner: the computer's pauses are not the
    cause. The log has no picture lines, so the swing itself is not seen in it.
  - schabert68's six frames, which show nothing, were at exposure 1 (period 14000, 20 s a frame), these at 4.7: the
    holder went nearly five times slower. So it is not known yet whether the two scanners differ or the two speeds.
  - tsaijack's order for the last frame (back over it at 300 dpi, colour forward, back, infrared forward, back to the frame
    before; three crossings of about 3 s) took the swing away on three strips of theirs. Not in this code.
- **A scratch along the whole film** holds back 8 to 10 % of the infrared, and the clear level taken per column took half of
  that for the column's own: `_unscratched` gives such columns the level of their neighbours.
- **The exposure of the preview stays 1.5** (reckoned 2026-12-19 at the author's word from what there is): 1.5 is
  the shortest at which the motor keeps up with a line of 300 dpi (22.5 s for the holder, the 135's line of 5.6 ms
  and its step periods). With our gain codes (white at half of full scale at exposure 1) open light then reads
  0.75 of full scale, so nothing clips, the holes and gaps included, and the plan of exposures made from the preview
  holds. On the owner's frame the film reaches 0.52 of white in red, 0.23 in green and 0.14 in blue at the 99th
  percentile (VueScan's pass at 1200, exposure 1): 0.39, 0.17 and 0.11 of full scale in the preview. Exposure 2
  would put open light at full scale and take 30 s for nothing the plan needs.
- **The command line** (written 2026-12-19): `python -m optiscan infrared [--dpi 400..3600] [--out DIR]`
  (`of135i.infrared_pass`), with the holder loaded: the preview to the far end, one pass back over the whole
  holder by the infrared light at `--dpi` along (default 1800), the chip brings the holder home. In the directory:
  `preview/`, `infrared/frame-1.raw` (the pass as it came), `logs/`, and `infrared.raw` with `infrared.json` (one
  value a pixel, 5184 across, lines from the home end on at the pass's dpi). Behind the steps `preview` and
  `frames` as the editor's. 0 done, 5 stopped, 7 nothing sent.
- **Across** (written 2026-12-19; by the edges of the holder's window at the author's word, since the holder is in
  every picture): `infrared.across_shifts` finds, per 400 lines with film, where the window begins and ends across
  in the infrared and in the red of the colour (the place half way between holder and film, to a part of a pixel)
  and takes the middle block; `infrared.moved_across` moves every pixel by the straight line through the two
  edges' shifts. The editor does it per frame before `infrared.raw` is written and keeps what it found in
  `infrared.json` (`joins.infrared_across`); no edges in the stretch, nothing moved. On the Toggle frame every
  block agrees: the colour's edge 0.5 pixels before the infrared's at pixel 980 and 1.4 after it at 4394 (red;
  green and blue the same to 0.3), so the infrared picture is 0.06 % the smaller across, which is what the vendor's
  resizing by the flash's factors is for; after the move the edges lie within 0.03. The earlier reading of a step
  of 1.5 pixels at the middle came from a few specks: of 759 infrared places 7 show in the colour, too few to tell
  a step from a slope. The edge is the holder's, not the film's: dust lying on the film may still be a part of a
  pixel off, and the marks stay 3 pixels wider than the place. The Toggle scan's own `infrared.raw` is
  moved the same way when it is written (`write_toggle`, `infrared.lay_across`, 2026-12-20; the shifts in
  `infrared.json`); a scan stored before that is as it was.
- **Reg 0x101 with the lamp off** (written 2026-12-19): on no recording of a 135i. A 135 reads the lamp bit clear
  then (d0 after every pass). In an infrared pass `FramePasses.expect` takes the status with the lamp bit clear or
  set, so neither answer stops the run, and the pass's result keeps what was read (`status_lamp_off`); every other
  bit is checked as in any pass.
- **Not written**: an infrared pass at 7200; the driver also takes 400 to 1200 along (`framescan.INFRARED_DPIS`),
  which the editor does not offer.
- **Not known** (a scanner's to answer): which of the two reg 0x101 reads; the level of the infrared white lines
  at our gain codes on another scanner; whether the infrared pass back lies on the colour as the 135's passes do.

### Frames at 7200 dpi (written 2026-12-28, on no scanner)

Frames with both rows of the sensor kept, lines of 10368 pixels: the editor's Ultra 7200 for a 135i. Behind the step
`ultra-frames`, which is in no build but one made for its trial (`OPTISCAN_TRIAL=ultra-frames`); the made-up scanner of the
tests is all it has run on (`tests/models/test_driver135i.py`, `tests/editor/test_station135i.py`).

- **What is the vendor's**: the line, the calibration and the shading table of its whole scan at 7200 (`session.shape` of
  7200: config "Speed1", 10512 pixels, reg 0x1d = 01, one table of 128144 bytes for both rows), which ran whole on two
  owners' scanners (2026-12-22 and 25). `scan.Scan` takes that shape for a pass of our own above 3600.
- **What is ours**: the 135's passes frame by frame on it (`framescan.FramePasses` as `driver135i.AsBothRows`): a fast move
  to the frame, the pass in eighth steps, the chip's return, the exposure by the line period as at 3600, a shading table
  for every exposure. A line of 7200 lasts two line periods (`Shape.line_periods`), so the step period is twice what the
  line period alone gives: with that our arithmetic gives the vendor's table (28000 ticks a half step) and its registers of
  the pass to the byte (`tests/models/test_135i.py`); in eighth steps 7000 ticks, regs 0xa5 and 0xab = 02, reg 0x2b = 10.
- **A run of its own from the home sensor**, every pass forward, the holder home after it. Not in the strip a preview leaves
  open: that run is calibrated for one row. The editor brings the holder home first (`limits` says `ultra_from_home`), and
  the run is then a later scan of the session (the step `again`). No infrared pass and no infrared white lines in it.
- **The two rows**: the even pixels see a place 4 lines of 7200 earlier than the odd ones, as on the 135. Measured on the
  pieces of 1024 x 1024 of both owners' whole scans, the fine detail along the film only: even against the mean of its odd
  neighbours fits best 4 lines later, correlation 0.47 to 0.65 on one unit (-0.2 to -0.3 unshifted) and 0.04 to 0.17 on the other,
  a flatter piece. `driver135i.aligned` takes the even pixels from line y - 4 (`wide.picked` without levels: the chip has
  shaded the lines already); frame-N.raw is the first 10368 pixels of the line.
- **Not known**: whether a line of two periods gathers light over both (then exposure 4 at 7200 is what 8 is at 3600, and
  red may run full earlier than at 3600); how even and odd columns differ in level after one table for both (0.2 to 0.6 %
  in the whole scans); the time of a frame (by the line: 82 s at exposure 1).

### Everything on an owner's 135i (2026-12-21, Scanner Tester 0.8.0) **[hw]**

The first owner ran every step (`local/owners/135i-schabert68/run5`; small copies of the scans, one pixel and one line in 12).
Ran for the first time on a real 135i, each to its end: the scan with infrared (Toggle; 72398 lines, 291 s), the preview to the far
end and the way home (46.6 s), frames backward and forward with crossings and two exposures (151 s), a frame and an infrared pass
of its own at 1800 (80.8 s), a stop in a whole scan and in a preview, three starts, loads and quits in a row without the power
switch, `out`. Reg 0x101 with the lamp off reads d0: the lamp bit is clear, as on the 135.

What it showed, and what was written for it the same day (on made-up scanners only, never run):

- **The rollers do not always take the holder**: 4 loads of 18. Reg 0x101 reads d9 to the end of the way in and f8 after it; in a
  good load the home sensor goes out after 0.65 s (d1). The holder has not moved. The motor stop leaves 031=f7 032=1d 100=f0 101=d8
  002=08 033=8e: the stage "not taken in". From there `load` selects the loader's sensor again (`load.LoaderSensor135i`), waits for
  the holder and makes the warm load (`Load135i(again=True)`); before, the scanner had to be switched off. The two loads of
  "Two loads that failed" on the 135 read the same (d9, f9, f8; ["Holder load"](session.md#holder-load)).
- **A holder still being pushed** when the load reads the state (032=1b 100=70 101=f0; two loads refused) is waited for, 5 s at most.
- **Taken out after the start** (031=ff 032=1b 100=70 101=f0, "started, holder out"): the load waits for it.
- **Taken out of a closed scanner and put back**: reg 0x101 = d8, reg 0x32 = 07. **Closed after a stopped scan**: 101=e8. Both have the
  standby bit of reg 0x31 low (77), which tells them from an open session, and are started as from f8.
- **After the eject** that follows a scan (031=f7 032=9f 101=f8, "ejected"): the quit without a move closes the session
  (`Quit135i(ejected=True)`), and the start goes on from there. In the editor Connect makes both. Since 2026-12-22 a build with the
  step `reload` loads the next holder from there at once, as the vendor's program does ("The load after a scan and its eject").
- **`out`** brought the holder out and stopped only because reg 0x32 read 1f after the move: bits 3 and 4 are set once the motor has
  run. The scanner then reads "started, holder", and the load that followed went through. With the check corrected `out` has not run.
  (It ran on 2026-12-22, with the holder in the slot and deep inside: ["The second run"](#the-second-run-of-our-driver-on-that-135i-2026-12-22-scanner-tester-0100-hw).)

**Where the pictures of a strip lie: one rule for both models** (`framescan.ahead_of`). The three passes of the 135i lay 118 lines
before, 2 and 102 lines after the lines they were sent over, where the 135 has a steady 230; the plan sent all of them 230 early, and
frame 2 lost 107 lines at its edge backward and 207 forward. Two things explain it: a crossing at 300 dpi gets 115 lines ahead of its
count while the motor comes up to speed (`scan.ramp_lag` gives 100 for it, with the other sign) and stays ahead, and a turn takes up
104 lines before the holder follows (75 to 93 were measured between passes there and back). With 126 lines after the preview this
gives 115, 0 and -104 for the 135i, and for the runs of the 135 of 2026-12-13 230 backward after the preview (227 measured) and 241
forward after a crossing (242 measured). `from_where` now plans each frame's stretch by its own passes, on both models; passes back
and forth over a frame take 104 lines more so that both have it whole. Not changed, for want of a measurement: runs that begin at the
home sensor without a preview, the passes at 7200 (`ultra_weave`) and the preview of the frames (`preview_weave`). Not run on either
scanner (it has since on the 135i, 2026-12-22, six frames in a row: ["The second run"](#the-second-run-of-our-driver-on-that-135i-2026-12-22-scanner-tester-0100-hw)); the 135i's figures are from one run, read off copies of 12 lines a step. Its preview lies 87 to 135 lines before a whole
pass at 3600 (the 135: 97). The infrared pass forward lay 92 lines after its colour frame backward.

**Every pass of a frame forward** (`from_where(..., forward=True)`, written 2026-12-25, not run on a scanner as a run). The holder
comes back to the start of the frames by a crossing before every exposure and before the infrared. Each crossing takes it 115 lines
further than is counted, and with no backward pass between them that would add up to 345 lines at the fourth pass. So every crossing
after the first pass of a frame is sent 120 lines shorter (`CROSSING_SHORT`; a 135i went from 118 to -2 over one), and by the
reckoning all passes of a frame lie within 25 lines. `forward_fits` refuses a plan by the same reckoning. What ran of it: a crossing
back and frames forward after it, on both models; two such crossings in one run with frames forward after each have not.

**The exposure a 135i's preview advises** (2026-12-21, read off the owner's run; not run on a scanner). The preview at
exposure 1.5 and the frames at 1 and 2 read the same levels of the same film (thinnest place of red 37800, 37800, 38700):
the shading table brings each pass to one level whatever its exposure, so the preview's exposure does not matter. But
`meter.channel_limits` took that level to be the 135's (`scan.FLAT[1]`), where a 135i's is 22 to 25 % lower
(`scan.flat`): its strip got 4.8 for red where 3.9 keeps the thinnest place below `HEADROOM`. The preview's `pass.json`
now has its `table_level`, which `app/scanning/scanner.py` plan hands on. The 135i's own exposure limits are still the 135's
(the pixel's well, `WELL`); the frame at exposures 1, 2 and 4 of Scanner Tester 0.9.0 shows where red runs full.

**The light and the line of a 135i in the editor** (2026-12-22, read off the same run): a line at exposure 1 takes 3.735 ms
(5364 lines at exposure 2 in 40.07 s, 5388 at 1 in 20.13 s; `models.Profile.seconds_per_line`), the film lies between pixels
976 to 984 and 4401 to 4440 of a line on two units (`across`), and at about 870 to 4297 on a third (its owner's measure,
2026-12-23): the place is looked for in every pass (`frames.film_place`). The passes of `framescan` bring open light to half of full scale at every
exposure and the shading table to 81920, 83968, 87552 (`scan.flat`), so that film's base in red is at 0.23 of the converter at
exposure 1, 0.46 at 2, 0.90 at 3.9 and over it at 5 (`picture/fill.py`, `scale_of`; by the 135's numbers it was shown as 0.72 at
3.9). Open light in its own white line is about 22300, 30700, 27900 on the measure of `meter.OPEN_UNIT`. How full a pixel can get
nobody has measured on a 135i: the exposures are planned with the 135's number, and the editor names it as not measured.

### The second run of our driver on that 135i (2026-12-22, Scanner Tester 0.10.0) **[hw]**

schabert68 (issue 3) ran every round, 117 commands; each that was sent came to its end, and two were refused before a write because the
scanner stood elsewhere. For the first time on a real 135i:

- **Without the switch**: a second whole scan with the holder inside (`again`), also after a stopped scan, twice; a second preview;
  the next strip straight after an eject (`reload`); `out` with the holder in the slot at switching on, and with it left deep inside
  after a load, where one move was enough.
- **29 loads of 29** took the holder at the first try (4 of 18 failed the day before). The second try of a load was not needed, so that
  repair has still not been seen at work. A start with a holder in the slot moves it out in 1.598 s, a quit in 0.88 s.
- **Six frames in a row**, back from the far end: 166.7 s, 35298 lines. All six whole, 0 to 24 lines from where the preview has
  them. **Two frames** and **one three times** (exposure 1 back, 2 forth, 4 back): whole too. A frame after a crossing at 300 dpi lies
  96 to 108 lines earlier than its motor place: the shift `framescan.ahead_of` plans with.
- **7200**: 72441 lines of 72441 in 565.7 s. Even and odd columns see a place 4 lines apart in all three colours (correlation 0.28 to 0.61
  against 0.14 to 0.22 unshifted), as on the 135; the colour rows lie 24 lines apart; even and odd columns differ by 0.2 to 0.6 % in level.
- **Repeated scans** at 1200 lie within 0 to 3 lines of 3600 on each other and differ by up to 1.4 % in level; two previews by 9 lines.
- **Exposure**: the level of a frame is the same at 1, 2 and 4 (the shading table brings every pass to one level); the lightest half per
  cent of the frame reads 28055, 28511, 29281 in red, so red does not run full at 4 on that film. The local noise in the
  flattest places, film grain included, in percent of the level (every twelfth pixel, one frame):

  | Level | red 1 / 2 / 4 | green | blue |
  |---|---|---|---|
  | 2000 to 4000 | 5.4 / 3.9 / 3.1 | 5.9 / 4.4 / 3.6 | 5.9 / 4.5 / 3.7 |
  | 8000 to 16000 | 3.9 / 3.1 / 2.7 | 4.5 / 3.8 / 3.7 | 3.7 / 3.0 / 2.6 |

  So exposure 2 takes most of what there is to take in the light parts, 4 still helps in the dense ones.

Not seen yet: a load that is asked for again after the rollers missed, the app itself on a 135i, and any of this on a second unit.
(Since then: the app of `trial-3` previewed and scanned on this first unit the same day, but its page showed nothing; another owner's 135i, none of
the three in the table below, ran the app from the sources, with changes of the owner's, on Windows 11 on 2026-12-23, by the owner's report: `docs/plan.md`, item 3.)

### Pins that differ from one 135i to another (2026-12-21)

A third owner's 135i (Apple silicon Mac, QuickScan Plus 2.8.8.1, Scanner Tester 0.5.0; `recordings/135i-jlwilliamsomaha`,
the analysis in `journal/2026-12-21/135i-jlwilliamsomaha.md`) reads two registers otherwise than the first owner's:

| Reading | First unit | Second unit | Third unit |
|---|---|---|---|
| reg 0x37 at power-on | 15 | 15 | 14 (bit 0 never set; 34, 74, b4 later) |
| reg 0x31, no holder | ff / 7f | fe | fe / 7e |
| reg 0x31, holder in | f7 / 77 | f7 | fe / 7e (bit 3 never low, 1061 reads) |
| reg 0x101, first read after power-on | 40 | 40 | d0 |
| the Eject button, interrupt byte | 44 | | 48 |
| the third film button | 04 | | 28 |
| a holder pushed in | 08 | 08 | no byte (eleven pushes) |

The vendor's program writes these registers back as it read them (reg 0x31 with only the standby bit changed: fe and 7e
on the third unit), so its sequences are the same on all three. Ours now are too: `sequence.UNIT_PINS` names reg 0x37
bit 0 and reg 0x31 bits 0 and 3, the 135i's checks (`start.start_kind_135i`, `ColdStart135i`, `BringOut135i`,
`load.Load135i`, `quit.Quit135i`, `calibrate.FrontEnd`, `of135i.stage`) take them either way, and `Sequence.set_bit`
writes what was read. Bit 3 of reg 0x31 therefore no longer tells a holder from none; the status (reg 0x101) and reg 0x32
still do. With the readings taken so, the third unit's start (no holder, and with the holder at the slot), load, scan
at 3600 and 1200, scan with infrared (Toggle), stop in a pass and quit are the recorded ones
(`tests/models/test_135i_units.py` replays the starts, the loads and the quits; the scans were replayed in scratch, with
the program's polls and its one extra red gain write after the white lines left out; the modes top, ladder, bw and
slides are not ours and part where the owner's settings do).

A holder pushed in sends no interrupt byte on that unit. The program there clears bit 6 of reg 0x35 (`0x35 = bb`,
`CAsic::LoaderEjectSel`) and reads regs 0x35 and 0x32 every 0.9 s: bit 6 of reg 0x32 then reads 1 with no holder at the
slot and 0 with one, and it loads 0.5 s after the change. Ours does not write reg 0x35: where its start left no holder
at the slot (stages "started" and "started, holder in") the load's wait takes reg 0x101 with the loader bit as the push
(`load.wait_for_insert(found=holder_at_slot)`), reads only. Its settings keys (`LoaderEjectSwitch`, `LoaderReadyReg`) are not in
our copy of the 135i's plist (2.8.8.2): his file most likely differs; not seen.

Starts from more warm states (2026-12-21, from the same recordings). Reg 0x101 = f0 or e0 (the holder taken out after
it came out; seven starts on the third unit, many on the second unit's Windows recordings, one refused on the first
unit by our tester) is a warm start with no holder: the program writes what it writes from d0, and reg 0x32 reads 1b
and 1d there for 03 and 05 (bits 3 and 4, `sequence.REG32_135I_KEPT`, set until the power goes; 1f for 07 when the
holder is pushed in). Bit 6 of reg 0x37 stays set after scans as bits 5 and 7 do (74 on the third unit, 75 on the
second): `start.REG37_135I_KEPT = e0`. Where a scan had been stopped before the program was closed (two starts), the
home sensor does not see the carriage after reg 0x32 bit 1 is cleared (reg 0x101 = d0 for d8): the program reads reg
0x100 twice and moves home, the start-up move's writes and tables with reg 0x02 = 1c (backwards), no reg 0x09 around
it and a feed of 71490 steps that the home sensor ends (0.23 s, reg 0x101 d9 then d8); the rest is as without it,
reg 0x32 reading 03 and 05 (the move clears the kept bits). Reg 0x02 stays 1c, and the load that follows writes the
way in as the long line it writes after the start-up move (`load.Load135i(moved=True)`, chosen by reg 0x02 in
`of135i.Run.load`). `ColdStart135i._home_move`; all eleven starts and the eight loads of the third unit are replayed.

The quit and the load from the other stages (2026-12-21, after GitHub issue 23, found by reading the code and on a
made-up scanner). `quit.Quit135i` took reg 0x32 as 03 or 05 only, so it stopped after its lamp-off and standby writes where
the start or a warm load had kept bits 3 and 4 (1b, 1d), and `eject` was refused there before any write. The program writes back what
it reads: the third unit's quit with no holder reads 43 and 45 and writes 41 and 47 ("open"). Both take the kept bits
now. A quit from 1b, or from 1d with reg 0x101 = d8, is still on no recording. **[not run on a scanner]**
A quit after a start that left the holder at the slot, nothing loaded, is on two recordings ("irpreview" of the third
unit, "panorama" of the first unit's second run): the quit of a loaded holder with reg 0x32 = 1f, 1d and reg 0x101 =
f8. It is `Quit135i(at_slot=True)`, the quit from stage "started, holder"; before, that stage had none.
The load from "started, holder" waited for the byte 08 alone, which the third unit never sends. In its two recordings the
holder was taken out and pushed in again, and the program saw reg 0x32 go 1f, 5b, 1f. Bit 6 shows only after its write
`0x35 = bb` (669 reads; without the write the first unit reads 1b), so ours reads reg 0x101 instead: f8, f0 with the holder
out, f8 (`load.HolderPutBack`; the pairs 1b with f0 and 1f with f8 are in our own logs of the first unit).
**[not run on a scanner]**

A start with a holder at the slot of a scanner just switched on (reg 0x101 = 48) goes by the step `out` first; in the editor
Connect makes it where `out` is allowed and refuses otherwise. Refused on any 135i before any write: reg 0x101 values on no
recording. The vendor's own load fails on the third unit when nobody pushes the holder (f8 after the way in, then a 3090-step move out), as
ours did twice on the first unit.

### Trials by owners, written 2026-12-19

- **Scanner Tester 0.6.0** (`tools/tester/drive.py`, program "OptiScan's own driver (trial)", a 135i on a Mac):
  the commands of `optiscan/plustek/model135i/of135i.py` one at a time, each on the owner's press: read the state; start, load,
  quit; scan at 1200; scan at 3600 and eject; scan with infrared. The gate is opened for the one step of the
  command and closed again. A command sends nothing unless the stage read is one it starts from
  (`of135i.STARTS_FROM`). The file to send holds each command's log (`optiscan/core/runlog.py`), its `<step>.json`,
  the calibration lines and a copy of the scan with every twelfth line and pixel; the scans stay on the owner's
  disk.
- **Scanner Tester 0.8.0** (written 2026-12-21, run only on the model of the scanner): what was still not known. The
  start, the load and the quit three times without switching off, and two strips in a row at 1200: a start from reg
  0x101 = f8 as our own quit leaves it, and the warm load after it, have not run on a scanner. The quit after a start with
  the holder at the slot. The editor's own passes as one command each (`optiscan/plustek/model135i/strip135i.py`): the preview at 300 dpi
  to the far end and home; frame 5 at exposure 2 and frame 2 at 1 and 2 on the way back; a frame in colour and by the
  infrared light alone at 1800; the preview stopped after a quarter. They leave the scanner as a whole pass does, so the
  quit follows. The first owner ran them all on 2026-12-21 (["Everything on an owner's 135i"](#everything-on-an-owners-135i-2026-12-21-scanner-tester-080-hw)).
- **After an eject** a real unit read regs 0x31 = f7, 0x32 = 9f, 0x101 = f8 (schabert68, 2026-12-20). The quit without a move
  and a new start go on from there, or the load `reload` ("The load after a scan and its eject"). Two recordings of the buttons
  (schabert68 2026-12-17 at 87.5 s, jlwilliamsomaha at 54.0 s) have another load after an eject, with the lamp on and a whole
  register table before the way in (reg 0x32 1f to 1d, 0x03 = 30, 0x101 dd, d5, f5, f4, then d5, dd, dc): both in a session
  with no scan. That form is not written.
- **The next Scanner Tester** (written 2026-12-22, not released, run only on made-up scanners; it became 0.10.0, and all of these steps ran
  that day: ["The second run"](#the-second-run-of-our-driver-on-that-135i-2026-12-22-scanner-tester-0100-hw)): the holder in the slot at power-on
  (`out`), two scans and two previews with the holder left inside, a scan after a stopped one (`again`), the next strip
  straight after an eject (`reload`), a holder left inside on purpose, 7200 (`ultra`). The steps and what each is to answer:
  `docs/plan.md`, item 3.
- **Trial build of the app** (`TRIAL=<steps> zsh packaging/macos/build.sh`, into `local/appbuild/dist-trial`
  or `dist-x86_64-trial`): the steps are in `trial.txt` inside the application and
  `packaging/optiscan_app.py` puts them into `OPTISCAN_TRIAL` at the start. In it the editor drives a 135i
  through `optiscan/plustek/model135i/driver135i.py` (Connect, the holder in, Preview to the far end, frames on the way back).

Not written: the load with the lamp on; a pass again with no new calibration; a load after a scan at 7200 and its eject; the
scan with infrared below 3600; the vendor's own separate infrared pass (`NegativeIR`, on no recording); passes over
the whole holder in the editor. Frames at 7200 are written and not tried
(["Frames at 7200 dpi"](#frames-at-7200-dpi-written-2026-12-28-on-no-scanner)).

No open project drives a 135i (searched 2026-12-19: SANE lists neither it nor its chip; VueScan is closed), so the
owners' recordings and the vendor's driver stay the only sources.
