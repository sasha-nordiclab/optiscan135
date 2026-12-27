# Infrared and dust

The infrared bit on a 135, how the vendor's program scans infrared on a 135i, and how that picture is read for dust. Our own
infrared passes are with their scanners: [the 135i](opticfilm-135i.md#the-scan-with-infrared-toggle-written-2026-12-19),
[the 8200i and 8300i](opticfilm-8200i.md).

Part of the [protocol notes](../protocol.md); the marks in square brackets that say where a statement comes from
are explained there.

## The infrared bit of the 135i on the 135 (trial of 2026-12-08)

Asked by the author: the 135 turned out to have the second row of pixels the
vendor never reads, so does it have the infrared lamp too? The driver of the
135i switches infrared in `CScan::Calibration` with two things only: the lamp
off (`CAsic::_LAMPPWR`) and bit 5 of reg 0x32 set (`IRMASK` 0x32, 0x20, 0x20).

Two trials on the 135, after the holder load, motor power off throughout
(scripts of the day, not in the repository; the blocks are in
`local/captures/irline-20261208` and `irline2-20261208`): the front-end
calibration as always (gain codes 27, 11, 21, white 31100, 41700, 35100), the
lamp off, then blocks of 128 lines read as the dark lines are
(`Scan._still_lines`), reg 0x32 put back to 9d after the blocks with the bit.

| block | red | green | blue |
|---|---|---|---|
| dark | 566.8 | 676.4 | 696.5 |
| reg 0x32 = bd | 566.7 | 676.4 | 696.6 |
| dark again | 566.9 | 676.6 | 696.8 |
| second run: dark | 569.8 | 678.3 | 698.5 |
| reg 0x32 = bd, reg 0x90-0x92 = 00 2a f8 (the 135i's `EXPB`, `TGMODE` 0) | 570.0 | 678.4 | 698.7 |
| reg 0x32 = bd, reg 0x8a-0x92 = 00 2a f8 three times | 570.3 | 679.0 | 698.7 |
| dark again | 569.9 | 679.1 | 698.7 |

The noise of a line is 35 to 44 counts, the blocks differ by less than a
count, in every eighth of the line as well, and that much the dark level
drifts between two dark blocks. Reg 0x101 read d8 with the bit set, as
without it. Before that the bit was set once from the state after `start`
(reg 0x32 9f to bf and back), nothing else changing.

So what switches the infrared lamp of the 135i lights nothing the sensor of
the 135 sees: no lamp, or none on that output of the chip. Which of the two
cannot be told from the outside. (Opened on 2026-12-11: the places for infrared LEDs on the lamp board, D1, D3, D5, D7 and
D9, are empty: ["The sweep with the slot empty"](exposure.md#the-sweep-with-the-slot-empty-2026-12-11).)

## How the 135i scans infrared (read 2026-12-12)

Read in the 135i's `ScanApi` of QuickScan Plus 2.8.8.2 (x86_64 slice, decompiled into `local/ghidra-135i`, project
`of135i`) and its settings file. Nothing was run and nothing sent to a scanner; there is no 135i to try it on. By the
author's decision of 2026-12-12 the infrared mode is for the 135i only: on the 135 it is not offered. **[mac]** **[cfg]**

- Two infrared modes, named in the settings as the film mode plus "IR" or "Toggle" (`CRegistry::ReadSettings`):
  - `NegativeIR`, `PositiveIR`: a pass of its own, three channels in a line as always, with the white lamp off and the
    infrared light on.
  - `NegativeToggle`, `PositiveToggle`: one pass in which whole lines alternate between the two lights; the driver
    hands the two pictures to the program (`apiReadDuplex`). `SetUserWindow` takes this mode when the program asks
    for both pictures and `EnableLightIRToggleScan` is 1, as it is in the file. Which line of a pair is the infrared
    one was not read; the order of `PIXELGAIN` (0xf000 three times, then 0x16000 three times) suggests the first.
- What the settings change against `Negative`: reg 0x32 bit 5 set in both; `PIXELGAIN` 0xf000 for infrared; in Toggle
  also reg 0x0c low nibble 1 (`CCDLMT`), reg 0x19 bit 3 (`CNT0_EN`) and regs 0x23-0x24 = 00 01 (`TGW`; the speed
  tables have 00 0f). The same in all three: reg 0x03 bit 4, reg 0x15 bit 4, reg 0x90 = 00 2a f8, `LINEGAIN` 0xd600,
  the speed tables and `LPERIOD`.
- The infrared pass: `SetScanParam` writes the mode's registers, then `CAsic::_LAMPPWR(false)` clears reg 0x03 bit 4,
  then reg 0x32 is read and written with bit 5 set. Its dark lines (`DarkShading`) are read with bit 5 cleared and
  the lamp still off, and the bit is set again after them. Nothing puts the lamp or the bit back after the pass: the
  registers of the next mode do.
- Toggle: the dark lines (`DuplexDarkShading`) are read with the lamp off, `CNT0_EN` off and bit 5 clear, after 100 ms;
  then all three are switched on again. `StartMove` doubles the step count and `StartScan1` the line count, so the
  pass takes about twice the time (the guide: 360 s for a strip with infrared). `CScanApi::StopScan` clears bit 5 and
  `CNT0_EN`; `CScan::StopScan` writes the stop register and then clears reg 0x15 bit 4.
- Calibration: `CScanApi::StartScan` calibrates a film source twice when the settings have `IRMASK`, the second time
  for infrared, with its own offset and gain search and its own dark and white tables under the infrared light
  (`LINEGAIN` 0xd600, `PIXELGAIN` 0xf000). Toggle has one gain and offset of the front end for both lines and a
  dark and a white table for each.
- All three channels of the converter carry infrared; the driver picks none and adds nothing up, and makes no map of
  defects: that is the program's work.
- The infrared picture has another magnification: every line of an infrared pass is resized across with factors
  read from the scanner's flash (`ReadIRScalingInfo`). Our driver never sends the flash requests, so these factors
  would have to be found from the pictures.
- No check of the model in the infrared code: everything hangs on keys of the settings file that the 135's file does
  not have. Reg 0x32 bit 5 is the only switch; no GPIO is used.

Not known: what `CNT0_EN` and reg 0x15 bit 4 do in the chip; what `EXPB` = 11000 is for; why Toggle sets `TGW` to 1;
the scaling factors. The author's way to the scale (2026-12-12): the first calibration holes of the holder are in
both pictures, so the infrared picture is laid on the visible one by them, across and along, before the frames
are compared; it is done since by the edges of the holder's window (["An infrared pass of its own"](opticfilm-135i.md#an-infrared-pass-of-its-own-written-2026-12-19-on-no-recording)), and so is the pass. The
picture side is prepared for a file `infrared.raw` beside `pass.raw` (`optiscan/picture/infrared.py`, `tools/passes/irdust.py`:
the infrared pass laid on the visible one, a mask of the defects and their places), tried on made-up data only.

## Infrared lines of a 135i read for dust (2026-12-18)

The infrared pass `-230855-infrared` (["Recordings of a 135i with VueScan"](opticfilm-135i.md#recordings-of-a-135i-with-vuescan-read-2026-12-18)) cut into its two pictures and given to
`optiscan/picture/infrared.py`, until then tried on made-up data only. The reads of 497664 bytes (16 lines of 5184
pixels, 3 channels, 16 bits) are the image; the even lines are infrared, the odd ones colour, 5280 pairs. The script
and the pictures are in `local/owners/135i-alfonscarpio/ir/`. **[trace]**

- **The chip does not put the three channel rows on one line**, in this mode or the plain one; VueScan does it in the
  program. Measured on film detail, R[y + d] lying on G[y]: the infrared pass, colour and infrared lines alike, red
  +12 and blue -12 lines (pairs), as the 135's `frames.SHIFT` (24, 12, 0); the plain pass at 3600 the same (first
  written here as red -25, blue +25: the reads of that recording's preview at 600 had been taken in with the pass,
  which turned the channels round; corrected the same day, see ["The 135i recordings worked through"](opticfilm-135i.md#the-135i-recordings-worked-through-2026-12-18)).
  Averaged without the shift, every speck of the infrared picture is three specks 12 lines apart, and the colour
  picture has coloured edges along.
- With the rows shifted the infrared lies on the colour within a pair along. First written here as 3 pairs (a
  correlation of line differences over the whole frame); the 700 specks matched one by one in ["The stored infrared
  pass and the marks of the Dust window"](#the-stored-infrared-pass-and-the-marks-of-the-dust-window-written-2026-12-18) give 0.5 to 0.9 pairs, and that is what the editor uses.
- Clear film reads about 53400 (95th percentile), the holder about 900. Column levels taken over the whole pass
  made the holder's own columns "clear" and marked its noise as dust: 1.0 million of the 1.15 million sure pixels
  were holder. Now `film_area` (infrared above half the clear level, 15 pixels of border left out) is all that is
  looked at.
- Grain and noise of the infrared over film, after dividing by the mean of 31 x 31 pixels: 0.8 % (robust sigma).
  0.07 % of the film's pixels are below 0.95, 0.01 % below 0.9. The thresholds of the made-up data (sure 0.75, maybe
  0.92) found the one large speck and missed the hairs and small specks that the infrared picture shows plainly.
  With sure 0.93 and maybe 0.97: 765 places on the frame, the hair and the specks marked where the infrared picture
  has them, checked by eye on a crop of 1400 x 1400 pixels. Small faint specks stay unmarked.
- Not done: the repair from this mask judged on the frame; other frames and films; the order of the channel rows in
  the passes at other resolutions and at 7200.

### The stored infrared pass and the marks of the Dust window (written 2026-12-18)

No scanner was asked; the one frame of the section above is all the real data. **[trace]**

- **The format.** A scan of a 135i keeps `infrared.raw` beside `pass.raw`: uint16 little-endian, one value per pixel,
  the lines and the width of `pass.raw` (5184 by the author's decision of 2026-12-18). `pass.raw` holds the colour
  lines as the chip sent them, the three rows not on one line, exactly as a pass of the 135 (`frames.shift` puts them
  there when a frame is cut). `infrared.raw` has that done: line y is the mean of the three infrared channels at the
  place where the colour picture has line y, the line the frame windows count in (blue's stored line). So a window
  cuts the same film out of both files and the colour path does not know that the file is there.
  `infrared.toggle_split` and `write_toggle` (optiscan/picture/infrared.py) make both files from the lines of a Toggle
  pass, a block at a time; this is what the driver of the 135i has to call when it has one. No driver calls it yet.
- **How far the infrared rows lie after the colour rows** was measured again for this, on 700 specks of 12 to 400
  pixels, each cut out of the infrared and looked for in the colour row of the same channel: 0.5 (red), 0.7 (green),
  0.9 (blue) pairs later, the same along the frame; `TOGGLE_LATE = 1`. The "3 pairs" of the section above did not
  hold: with 3 the specks of the colour picture lay 2 lines after their infrared ones, with 1 on them. `infrared.aligned`
  is no witness here: on this frame it gave (1, 3), (-2, -2) or (-5, -3) for the same data depending on the piece it
  was given (its score has no clear top along a hair), so the Dust window does not ask it. The rows among themselves:
  red 12.05 to 12.17 after green, blue 12.03 to 12.26 before, in infrared and colour alike.
- **Across**, the colour speck lies 1.5 pixels to one side of its infrared one in the pixels below about 2900 and 1.5
  to the other side above about 3100, a step and not a slope; the cause is not known (two infrared lights at the two
  ends would do it for dust that lies above the film). Nothing corrects it: every mark is 3 pixels wider than the
  place.
- **Marks.** `infrared.window_mask` reads one frame window with 64 pixels around it (2.6 s for a frame at 3600) and
  `infrared.shapes` turns each defect into what a brush would paint: a compact one into a point with the radius that
  covers it, a long one into a line of points along it with half its width, a hair that folds back cut in two until
  the pieces are lines. On the frame: 722 places, 26 of them lines, no pixel of the mask left uncovered. The editor
  (app/scans/dust.py) makes a Dust dot of a point and a Scratch stroke of a line, `"ir": true` on each, in the pixels of
  the exported frame; a checked Area is not made, since it would say that a person looked at everything inside.
  They are put into the record of a frame once, the first time the Dust window asks for it, and are marks like the
  hand ones from then on; "Redo from infrared" finds them anew in the place of the infrared marks that are left.
- **After the code review of 2026-12-18** (the numbers above are of the code before it):
  - The mask is worked in bands of lines from the mapped files (`infrared.mask_in_bands`): the film's level, the
    clear level of each column and the fit of the colours are found first from a few lines of the whole window, the
    rest reaches a known number of lines (50 for the film area, 168 for the local level) that are read with each
    band, and defects are joined across bands as runs of the whole picture. With the plain local mean the mask of the
    frame is the old one to the pixel. Memory that Python holds at the most: 250 MB for the frame at 3600 (before:
    980 MB, 2.3 GB of the process), 350 MB for a made-up window of 9900 x 10300 (a frame at 7200 and full width);
    time 2.5 s at 3600 as before, 19 s for the made-up 7200 window (the whole picture at once took 10 s and 5 GB:
    the bands read 336 lines of their neighbours each).
  - A defect wider than the box of 31 pixels was found only along its rim: the mean of the box took its middle for
    clean film (a strip of 60 x 200 pixels at 30 % had a fifth of its pixels in the mask), and one that let under
    half the light through and filled a box of 101 pixels was taken for the holder. Now the local level is the mean
    of the pixels that are not plainly dark (below 0.9 of the largest 8 x 8 mean within 100 pixels), from a box of
    127 pixels where the box of 31 has under a tenth of them, and a dark place with film all round it is film
    (`_local_level`, `film_area`). Such a strip and a disc of 80 pixels are marked whole. Left as it was: the middle
    of a defect wider than about 120 pixels, and a dark place that reaches the border of the window. On the frame:
    742 places instead of 751 (754 marks instead of 764), mask 158226 pixels instead of 143161; no place lost, none
    new, every added pixel on the rim of a place that was there (the mean no longer rises beside a defect), 91 % of
    them within 2 pixels.
  - The marks are put in once for every cut of the frame: `"infrared": {"places", "window"}` in its record names the
    window. The same window: nothing is looked for again, what the person rubbed out stays out. Cut anew: since
    2026-12-24 the marks go with the film, and only what was not looked through before is (`dust.Marks.follow`,
    `docs/editor.md`, Dust).
  - Black and white film (the scan's film is "bw") gets no marks by itself: silver is as dark in infrared as dust.
    Chromogenic film is clear in infrared but the editor cannot tell it from silver film yet; for it "Redo from
    infrared" puts the marks in on request.
- **Settings** (General, shown only with a 135i connected or a scan with `infrared.raw` open; `editor.json`):
  `infrared` (on unless false) and `infrared_mode`, "toggle" (lines alternate in one pass, the only way recorded) or
  "separate" (a pass of its own on the way back, never tried). `scanner.infrared_choice(scans, model)` in
  app/scanning/scanner.py is where a scan of a 135i has to read them; nothing reads the mode yet. Off, the Dust window puts
  no marks in by itself. (Since 2026-12-19 a scan reads it; the separate pass ran on an owner's 135i on 2026-12-21, one frame at
  1800: ["An infrared pass of its own"](opticfilm-135i.md#an-infrared-pass-of-its-own-written-2026-12-19-on-no-recording).)
- The stand-in scan `local/scans/135i-ir-20261217` (not in the repository) is that frame cut with `write_toggle`.
- Not done: the repair from these marks judged by eye; a second frame; other resolutions (the lag is of 3600 only).

### A second look for small dust (2026-12-27)

No scanner was asked: stored scans of two owners' 135i and an 8200i, 13 frames. **[trace]**

- **What is missed.** The infrared picture is soft by itself. A speck of 4.5 x 4.5 pixels in the colour (3600 dpi) is about 9 lines by
  11 pixels wide in the infrared, and as much paler; the vendor's Toggle at true 3600 is no sharper across (11.3) and little along (7.3
  to 8.3). So most specks under 30 um stay above the levels 0.93 and 0.97, and an infrared pass at 3600 in place of 1800 brings
  only 4 to 19 % more places. Lower levels alone mark the noise.
- **What is asked instead** (`infrared._faint_specks`). The colour picture says where a small spot is dark in all three colours, more than
  0.15 in the logarithm, 3 to 120 pixels large. Dust and grain and fine detail all look so. Then the infrared is asked at that place
  only: the light the spots hold back, blurred as the infrared is, foretells what a speck would show there, and the
  infrared over 31 x 31 pixels is compared with it. Taken is what shows more than 0.8 of what is foretold, alike by more than 0.55.
  Dust answers 1 to 2.5 times what is foretold, everything else about 0, with a gap at 0.5 to 0.8.
- **How many, and how many false**:

  | Frame | Places before | Places now | Added, counted for the check | Of them false |
  |---|---|---|---|---|
  | A1 | 551 | 840 | 292 | 14 |
  | A2 | 441 | 717 | 279 | 1 |
  | A3 | 411 | 899 | 495 | 4 |
  | A4 | 793 | 1836 | 1063 | 20 |
  | B1 | 741 | 1372 | 631 | 4 |
  | C1 | 144 | 232 | 89 | 0 |
  | C2 | 1118 | 1931 | 824 | 10 |
  | C3 | 927 | 1528 | 601 | 12 |
  | D1 | 737 | 1110 | 349 | 7 |
  | D2 | 209 | 461 | 246 | 2 |
  | D3 | 95 | 173 | 77 | 0 |
  | D4 | 143 | 247 | 100 | 2 |
  | E1 | 508 | 712 | 208 | 7 |

  A, D, E: a 135i, infrared at 1800 (D: colour at 1800, its infrared first laid on the dust as the program does for new scans); B: the
  vendor's Toggle of another 135i at 3600; C: an 8200i, infrared at 1200 with `LOW_LEVELS`.

  False marks were counted two ways: by chance, with the infrared moved 60 lines or pixels aside (four ways), and by a control
  that dust cannot pass, spots *lighter* than the film in the colours and in the infrared. Of all 13 frames 1.6 % (83 of 5254). A second
  reckoning, the colour against its own infrared mirrored or turned, gave 0.9 to 1.2 %; of 120 added marks looked at none was clearly
  false and about 6 were doubtful. The settings were
  first chosen on frames A to C and tried on D and E; the last of them (the window, the likeness) on all 13.
- **The first look is as it was.** A spot within 5 pixels of one of its marks is left to it, and what the second adds has a value of its own in
  the mask (64). It reads the same
  lines, so the first look's mask is that of 0.3.5 to the last pixel on all 13 frames.
- **What it costs**, on an M3: a frame's marks are found in 1.0 to 1.2 s, before in 0.6 to 0.8; the repair of three
  frames took 8.6, 14.7 and 17.6 s, before 8.0, 12.7 and 15.8, with 792, 2036 and 1907 marks for 516, 989 and 1109. No more memory.
- **Where it is not used**: a colour picture coarser than 1800 dpi, which does not show such specks.
- An infrared picture that does not lie on the colour (scans of the first versions, up to 140 lines off) gets next to nothing from it.
- **Found on the way, older than this and left as it is**: `CELL` is named twice in `infrared.py`, 8 for the level of the film and 24 for
  `_borne`, and since 0.3.0 the level is worked with 24. It then reaches 351 lines and a band is read with 168, so the marks hang a
  little on the bands (0 to 2600 pixels of a frame). With 8 they do not, but a band of film under the edge of two frames is marked wrongly.
- Not known: other films than colour negatives; a scan at 7200 and one whose infrared is at 600 (only made-up film at 7200).
