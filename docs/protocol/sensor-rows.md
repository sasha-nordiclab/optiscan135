# Both rows of the sensor (sensor speed 1)

The settings of the sensor the vendor's program never uses, and how both of its rows are read and made into a picture.

Part of the [protocol notes](../protocol.md); the marks in square brackets that say where a statement comes from
are explained there.

## Sensor settings the vendor does not use (read 2026-12-07; speed 1 tried once that day)

`ScanInfoVID_07B3_PID_1422.plist` **[cfg]** and the driver **[mac]**. Of
this only the `Speed1` register set has been sent to the scanner, once, in a
calibration (["Sensor speed 1 on the scanner"](#sensor-speed-1-on-the-scanner-2026-12-07-1930) below).

- `HWDPI` 7200 and a register set `Speed1` (`SENSORSPEED` 1) beside the
  `Speed2` (`SENSORSPEED` 2) that every mode of this model includes. The two
  differ in regs 0x18 (10 for 00), 0x5a/0x5b (2a6a for 6222), 0x52 to 0x57
  (the same six values in another order), 0x70 to 0x73 (0a0b0b0c for
  00010102) and bit 7 of 0x32 (clear for set). `AreaPage` is 10368 units wide
  at 7200 per inch, twice the 5184 pixels of a line. With `StaggeredLine` -4
  this reads like a sensor of two rows of 3600 per inch set half a pixel
  apart, 7200 per inch across when both are read. Whether this scanner's
  sensor is one is not known. (It is: ["Sensor speed 1 on the scanner"](#sensor-speed-1-on-the-scanner-2026-12-07-1930),
  ["A pass at sensor speed 1 on the scanner"](#a-pass-at-sensor-speed-1-on-the-scanner-2026-12-08-1030).)
- `SoftwareAverage` 1, `MULTITG` 0, `MultiExposure` 1 (see ["Longer exposure"](exposure.md#longer-exposure-in-the-vendor-driver-read-2026-12-07)).
- The driver has the code for such a sensor. `CAsic::SensorDpi` is `HWDPI`
  (7200); the resolution across is that divided by the sensor speed.
  `CScan::SetScanBuf`: when the resolution asked equals the sensor's, the odd
  and the even pixels of a line are taken from lines `StaggeredLine` apart (4
  at 7200 per inch, the sign from the parity of STRPIXEL - TGW - 2 x TGSHLD),
  and `GetStaggeredColorLine` puts a line together from six rows, two per
  colour. With this model's config that branch is never reached: every mode
  includes `Speed2`, and `PhysicalDpi` is 3600.
- What a line at speed 1 would be, by `CScan::MaximizeGain` (the white line of
  the calibration): STRPIXEL = TGW + 2 x TGSHLD + dummy = 35 as now (regs 0x21
  to 0x24 are the same in both sets), pixels = `AreaPage` 10368 x 7200 /
  (sensor speed x `UnitDPI` 7200) = 10368, so ENDPIXEL 10403, DPISET 1200 as
  now; 62208 bytes. `CAsic::SetMAXWD` (regs 0x28 to 0x2a): pixels / 2 + 10871,
  which gives the recorded 0x2b77 for 512 pixels and 0x3497 for 5184, and
  0x3eb7 for 10368 (10871 = 2718 x 4 - 1, 2718 being the step of the addresses
  in regs 0xe0 to 0xf7; those look like memory regions, not sensor clocks, and
  are the same for the short and the whole line). Reg 0x2b for one such line:
  08. The line period stays 14000 ticks of 400 ns; `CAsic::PixelTime` gives
  300 ns a pixel, so 10438 pixels take 3.1 ms of the 5.6.

`calibrate --sensor-speed 1` (`optiscan/plustek/sequences/calibrate.py`, `session.SPEED1`) is the
trial for this: the front-end calibration with the `Speed1` values in the
register table and the white line read with 10368 pixels; motor power off as
in every calibration scan, the short black scans unchanged. Reg 0x32 then
reads 1f after the table instead of 9f: bit 7 is an output the two sets
differ in, and what it switches on this board is not known.
`tools/trials/sensorline.py` says of the stored line whether neighbouring pixels are
each their own or repeat in pairs. If they are their own, a pass needs the
shading table at twice the length (where the chip keeps it has not been read)
and the two rows brought together 4 lines apart.

### Sensor speed 1 on the scanner (2026-12-07 19:30)

`calibrate --sensor-speed 1` after `start` and `load`, holder in, open light;
lines in `local/captures/calibrate-20261207-193038-speed1`. Registers after:
0x01 = 02, 0x02 = 00, 0x03 = 20, 0x31 = f7, 0x32 = 1d (9d at speed 2: bit 7
clear, as written), 0x33 = 2e, 0x35 = fb, 0x100 = f0, 0x101 = d8; reg 0x101
went through the same values as in a calibration at speed 2. Nothing was sent
after it: neither `scan` nor `quit` has been run from 0x32 = 1d. **[hw]**

- The white line came whole, 62208 bytes, 10368 pixels. Mean 30950, 41033,
  34818 as the command counts it, against 31138, 41583, 34786 at speed 2 an
  hour before; gain codes 47, 37, 43 against 46, 37, 43. A pixel at speed 1
  gets the light of a pixel at speed 2, not half of it.
- Covered pixels at the start: 60 against 31, and the two after them at half
  level where speed 2 has one. The same width read twice as often.
- Neighbours do not repeat. With the slow change along the line taken out,
  pixels differ by 1.07, 0.89, 1.22 % rms (speed 2: 1.07, 0.88, 0.97); the
  mean difference inside a pair (pixels 2k, 2k + 1) over that across pairs is
  1.02, 0.98, 1.00.
- The line of speed 2 is the odd pixels. The unevenness of a speed 2 white
  line follows that of the odd pixels of this line, one pixel on (speed 2
  pixel k against pixel 2k - 1), with a correlation of 0.21, 0.14, 0.13,
  which is what two speed 2 lines of different runs give against each other
  (0.21, 0.14, 0.12; the rest is noise of single lines). Against the even
  pixels it is 0 (below 0.03 at that shift, below 0.07 at any within 6
  pixels). So the even pixels are lit pixels of their own that the vendor's
  mode never reads.
- Blue: the even pixels read 1.5 % above the odd ones; red and green are
  level (0.999, 0.998).
- Black at unit gain is 190 to 230 counts higher than at speed 2 (2689, 2721,
  2679 at offset 0x80 against 2498, 2492, 2455), so the offsets came out -7,
  -12, -8 for 7, 8, 10. Not looked into.

What this does not show: that the even pixels sit half a pixel between the
odd ones. Over open light there is no picture to tell by; it takes a pass, or
at least lines over an edge, read at speed 1. It is what a sensor of two rows
of 3600 per inch would give, and what the driver's unused staggered-line code
is for. `tools/trials/sensorline.py` takes the file `white-line.bin`, not the
directory.

Along the holder: `scan --dpi 7200` (`session.PASS_DPIS`). The motor's quarter
steps are 1/14400 inch, so two a line give 7200 lines per inch with the
arithmetic of ["Other resolutions"](passes.md#other-resolutions-in-the-vendor-driver-read-2026-12-07-300-dpi-run-once-that-day-by-prescan): step period 14000 x 7200 / (3600 << 2) =
7000 ticks, the scan table of the pass with twice the exposure in quarter
steps, which has been run; the line period stays the vendor's 14000, STEPNO 2,
reg 0x2b 08, LINCNT 72437 (72000 + 48 + 1 + 388), 2.25 GB, twice the time of
the vendor's pass. The sensor rows lie 48 and 24 lines apart. A line is as
wide and as long exposed as at 3600 and the holder moves half as far during
it; `optiscan/film/frames.py` averages two lines to a pixel, which gives the light of
the pass with twice the exposure without any place running out sooner. Quarter
steps only. Not the vendor's (`PhysicalDpi` 3600).

### A pass at sensor speed 1 on the scanner (2026-12-08 10:30)

`speedtest` (`optiscan/plustek/trials/speedtest.py`) after `start` and `load`, film in the
holder: the calibration of `calibrate --sensor-speed 1`, then lines 3338 to
4937 of the whole pass twice, first at sensor speed 1 (10368 pixels a line,
62208 bytes), then, with the `Speed2` values written back (regs 0x18, 0x52 to
0x57, 0x5a, 0x5b, 0x70 to 0x73, bit 7 of reg 0x32), at speed 2. Both passes
without the chip's shading table: reg 0x01 = 02 in the registers of the pass
and the start with 03, as the calibration scans, for 22 and 23; the window
and MAXWD of the wide white line (0x86/0x87 = 28a3, 0x29/0x2a = 3eb7), reg
0x2b for lines of 62208 bytes. No dark or white lines, no table upload. Not
the vendor's. Data in `local/scans/20261208-speedtest`. **[hw]**

- Both passes came whole: 1600 lines each in 9.0 s, the move to the lines
  1.6 s, the holder back 2.3 s after the last data, the same for both. The
  chip and the USB keep up with twice the data of a pass. Gain codes 3, 0, 0
  (the half-scale target of the passes frame by frame), offsets 38, 41, 43.
- After the run: 0x01 = 22, 0x02 = 30, 0x03 = 20, 0x32 = 9d, 0x100 = f0,
  0x101 = f8, what a pass leaves; `quit` ran from it (move 0.915 s). Reg 0x32
  read 1d before the `Speed2` values went back, as on 2026-12-07.
- The even pixels are a row of their own, read two lines apart from the odd
  ones. The high pass along the sensor of the even pixels against the mean of
  their two odd neighbours correlates best with the even pixels taken two
  lines earlier: 0.80, 0.74, 0.63 (red, green, blue) against 0.36, 0.27, 0.23
  on the same line and 0.18, 0.13, 0.10 two lines later. Two lines of a pass
  at 3600 are the config's `StaggeredLine` 4 at 7200.
- Across, the even pixels sit half way between the odd ones: against the odd
  picture resampled at k + s the correlation is highest at s = 0.5 (0.77,
  0.71, 0.59; 0.59, 0.53, 0.44 at s = 0 and at s = 1). A row that only
  repeated the mean of its neighbours would give the same s; the row
  distance above is what says these are other pixels. So the sensor has two
  rows of 3600 per inch half a pixel apart: 7200 per inch across.
- Level: even over odd 1.000, 0.998, 1.025. Blue again reads higher on the
  even pixels (1.5 % on the white line of 2026-12-07).
- What it adds on film: the power along the sensor above 1800 cycles per
  inch (3600 dpi), against the power of the difference of adjacent lines (an
  upper bound of the noise), is 1.22, 1.16, 1.11 times in 1800 to 2250 and
  1.07, 1.05, 1.03 and less above. The picture ends at about 4500 dpi, as the
  blade said (["The blade on the scanner"](pictures.md#the-blade-on-the-scanner-2026-12-07-2013)): the lens, not the sensor.
- Below 1800 cycles per inch the picture of 10368 pixels has twice the power
  of the odd pixels alone, which read the same as the pass at speed 2 (within
  1 %): twice the pixels in the same time. Summed in pairs they should give
  the noise of twice the exposure without a longer pass; the noise of the
  pairs has not been measured.

Not done: a shading table for this mode (the unevenness of the columns is
1.2 to 1.3 % rms and was taken out from the pass itself), a whole pass, the
colours brought to the same line in the pictures `tools/trials/speedtest.py` writes
(they show colour fringes), and any measure of noise. One run on one stretch
of one frame.

### Noise of pixel pairs at sensor speed 1 (from the trial above)

The same two passes, a scratch script of the day: blocks of 16 x 16 pixels of
3600, the flattest fifth of them chosen on the pass at speed 2, lines 260 to
1560; a pair is an odd pixel and the even pixel beside it taken two lines
earlier, averaged. Noise of the pairs over the noise of the pass at speed 2,
in dense, middle and thin film: red 0.91, 0.94, 0.91; green 0.92, 0.93, 0.91;
blue 0.89, 0.91, 0.86. The odd pixels alone equal the pass at speed 2 within
1 %. Twice the light would give 0.71 if the noise were the scanner's alone;
in flat film most of it is grain, which both rows see (the noise there is
about 4.5 % of the level). One stretch of one frame.

### A whole pass at sensor speed 1 (written 2026-12-08)

`scan --sensor-speed 1` (`optiscan/plustek/sequences/widescan.py`, `WideScan`) and, frame by
frame, `scan --plan <prescan> --sensor-speed 1` (`WideFramePasses`). Not the
vendor's; `tests/driver/test_widescan.py` runs both on the model of the scanner. The
whole pass and the scan frame by frame each ran on the scanner once (below).

- The set-up and the front-end calibration are those of
  `calibrate --sensor-speed 1`; the pass is that of the trial above: scan
  mode 03, reg 0x86/0x87 = 28 a3, reg 0x29/0x2a = 3e b7, reg 0x2b by
  `CAsic::SetBUFSEL` for lines of 62208 bytes. After the holder is back the
  registers of speed 2 are written again and reg 0x32 gets its bit 7, as the
  trial did between its passes.
- The chip's shading table is 5184 entries long, and where a table of twice
  the length would go is not known, so none is uploaded. In its place, the
  holder at the home sensor and motor power off: 64 dark lines at the
  vendor's line period, 64 more at every longer line period of the run, the
  lamp on again, 64 lines of open light. They are read as the dark lines of a
  longer exposure are (`Scan._still_lines`) with the line of speed 1 and
  reg 0x27 = 40: 64 lines of 62208 bytes are the 3981312 bytes of the
  vendor's 128 lines, one read. The offsets stay those of the dark lines.
  New on the scanner: these still scans at speed 1, a pass at speed 1 of
  more than 1600 lines or at a longer line period, `quit` right after the
  registers of speed 2.
- The driver writes what the sensor gave to `sensor.raw` (frame by frame:
  `frame-N-sensor.raw`) with `sensor.json`. `optiscan/picture/wide.py` then
  writes `pass.raw` (`frame-N.raw`) with lines of 10368 pixels and a `.json`
  beside it that says so: every sample less its dark level at the line
  period of the pass, times the level asked for open light over the open
  light it gave less its dark level, the gain limited to 0xffff / 0x4000 as
  an entry of the chip's table is (`optiscan/plustek/chip/shading.py`); and the pixels with
  an even number taken from two lines earlier (four at 7200 lines per inch).
  `python3 tools/passes/wide.py <directory>` does it again from the stored files.
  On the pass of the trial the correlation of the fine detail of even and
  odd neighbours goes from 0.49 to 0.82 by it. The flat field itself has
  only been run on made-up still lines: the trial took none.
- Only 3600 and 7200 lines per inch along the holder (the rows are a whole
  number of lines apart at these), only with levels that keep open light
  below full scale, frame by frame only forward passes with the chip's
  return.
- Frames, pictures, the editor and `tools/passes/cut.py` take lines of either width
  (`frames.pass_width`). A picture has square pixels at the lower of the two
  resolutions: a pass at 3600 lines per inch gives pictures of 3600 with
  pairs of pixels averaged, a pass at 7200 pictures of 7200 with nothing
  averaged. A frame cut from the trial's pass at speed 1 this way correlates
  0.98 to 0.99 with the same frame of its pass at speed 2.
- A cancelled pass at speed 1 (the Eject button of the page or the scanner)
  ends as at speed 2, the chip bringing the holder home, and then writes the
  registers of speed 2 back as the end of a whole pass does, so that the
  eject can follow (it reads reg 0x32 = 9d). Written 2026-12-11; not run on
  the scanner. (It ran that evening, frame 4 in ["Both rows by default"](#both-rows-by-default-the-normal-scan-and-ultra-resolution-2026-12-11).)
- The stripe correction of the pictures smooths over a number of pixels, so
  on a pass at 7200 across it reaches half as far over the film. Not
  adjusted.

### The whole pass at sensor speed 1 on the scanner (2026-12-08)

`scan --sensor-speed 1` after `load`, film in the holder, everything else the
command's defaults (3600 lines per inch, exposure 2, quarter steps, our
levels): `local/scans/20261208-wide`. First try. **[hw]**

- 36219 lines of 36219, the pass 405.6 s (the 405.6 s of a pass at speed 2
  with exposure 2), the holder back 15.5 s after the last data, the quit move
  right after the registers of speed 2 0.915 s, the holder at the slot.
  After the pass 0x01 = 22, 0x02 = 30, 0x32 = 9d, 0x101 = f8, as after any
  pass. Gain codes 27, 11, 21, offsets 24, 34, 30.
- The still scans of 64 lines at speed 1: dark 0.42 s, dark at exposure 2
  0.79 s, open light 0.42 s (64 lines are 0.36 and 0.72 s). Dark 540, 650,
  659 counts (LINEDARK asks for 768), at exposure 2 +2.8, +2.3, +2.0. Open
  light 46100, 46400, 46600, nowhere above 49700, so not cut off; over its
  64 lines it drifts by less than 0.1 %. Open light less dark, even pixels
  over odd: 0.999, 0.998, 1.015; from column to column it varies by 0.5,
  0.4, 0.8 % rms, which is what the flat field takes out.
- `sensor.raw` and `pass.raw` 2.25 GB each. In film (frame 1, lines 5000 to
  7000) the fine detail of even and odd neighbours correlates 0.49, 0.53,
  0.38 as the sensor gives it and 0.89, 0.86, 0.80 in `pass.raw`; the level
  of even over odd pixels goes from 1.000, 0.997, 1.019 to 1.000, 0.999,
  1.004. Nothing at 65535. The bars of the holder read 181, 65, 48.
- Six frames found, 5093 to 5115 x 3480 to 3491 pixels of 3600 (pairs
  averaged); positives made, looked at as the preview sheet only: no stripes
  or steps to be seen at that size.
- Noise in frame 1, pairs against the odd pixels alone (what the vendor's
  mode reads), flattest fifth of 16 x 16 blocks, dense, middle and thin
  film: red 0.95, 0.95, 0.95; green 0.94, 0.95, 0.93; blue 0.93, 0.92, 0.91.

### Frame by frame at sensor speed 1 on the scanner (2026-12-08)

`prescan` (speed 2 as always, 17.0 s, six frames, exposure 3 for all), then
`scan --after-pass --plan <prescan> --sensor-speed 1`:
`local/scans/20261208-wide-frames`. First try, the same film as the whole
pass above. **[hw]**

- Gain codes 7, 0, 0 (white aimed at half of full scale: 32900, 39600,
  33900, the highest column 42100), offsets 34, 38, 41. Still scans: dark
  0.41 s, dark at exposure 3 1.16 s (+4.1, +3.4, +3.2 counts), open light
  0.41 s.
- Six passes of 5513 to 5537 lines at exposure 3, 92.6 to 93.1 s each, the
  move to the frame 1.6 to 12.8 s, the holder back 4.1 to 15.3 s after the
  last data, then the registers of speed 2 and the quit move, 0.915 s.
- Nothing at 65535 in the frames looked at (1 and 4); even and odd
  neighbours correlate 0.52 to 0.74 as the sensor gives them and 0.84 to
  0.93 after `optiscan/picture/wide.py`, the level of even over odd pixels
  1.000, 0.999, 1.004. The pictures were not looked at.

### Both rows by default: the normal scan and ultra resolution (2026-12-11)

From 2026-12-11 the normal scan reads both rows of the sensor (sensor speed 1)
and averages each pair of neighbouring pixels (2i, 2i+1) into one, after the
flat field and the two-line shift of `optiscan/picture/wide.py` (`develop(...,
average=True)`): `pass.raw` of 5184 pixels a line as before, `pass.json` with
`"averaged": true`, `sensor.raw` (or `frame-N-sensor.raw`) removed. "Ultra
resolution" keeps the 10368 pixels. One row (speed 2) is left only where speed
1 cannot run: the 300 dpi preview and `prescan` (the rows are not a whole
number of lines apart there), passes below 3600 dpi, `--vendor-levels` and
`--open-light`. `WideFramePasses` takes the forward chains of
`framescan.chain_sweeps` ("stay", "here") and the exposures of OptiScan.
Decided by the owner; written and run the same day. **[hw]**

On the scanner, 2026-12-11 evening, through the editor, the same strip:

- Frames 1 and 2, normal, exposure 1, one forward chain: 72 s in all with the
  calibration; frame 1 move 1.2 s, pass 30.5 s, stopped without the return
  (0x101 = d0); frame 2 from there, 30.5 s, the holder back 4.9 s after the last
  data. The frames averaged to 5184 pixels and laid into one pass.raw; no sensor
  files left. The first chain at speed 1 and the first exposure 1 at speed 1.
- Noise of frame 1 (`optiscan/picture/noise.py`, blocks of 32), the averaged
  pass against the same frame at speed 2 and exposure 1 scanned an hour before:
  whole frame red 0.92, green 0.81, blue 0.84; dense film 0.90, 0.88, 0.91;
  signal to noise 39 to 42, 33 to 41, 26 to 31. Levels within 0.5 %.
- Frame 3, ultra resolution, exposure 2.8 (the preview's advice; dark lines at
  2.8 taken once): move 4.8 s, pass 86.8 s, return 6.8 s; pass.raw of 10368
  pixels, the window across doubled. The first try was not joined:
  `optiscan/picture/merge.py` took `frame-1-sensor.raw` (kept in ultra) for a second pass;
  fixed. The second try joined, but no pass.json was written beside the joined
  pass.raw, so the editor read it as 72438 lines of 5184; `app/scanning/scanner.py`
  `join_frames` and `join_preview` now write it.
- Frame 4, normal, the page's Eject 3.5 s after the job began: the pass was
  under way (8 lines of 62208 bytes in `frame-1-sensor.raw`); cancelled, the chip
  brought the holder home, the registers of speed 2 written back
  (`Wide._cancelled_home`), the quit move; "Cancelled. Holder out." The first
  cancelled pass at speed 1.

Ctrl-C of the command line, the same evening: `prescan` (speed 2, 300 dpi)
interrupted at 30 % of its pass (8.9 s). One line ("interrupted: the scanner may
still be moving; ..."), exit code 130, nothing written after it. The scanner
read 0x01 = 23, 0x32 = 99, 0x101 = 85 (motor bit and lamp set, the holder away
from home), the owner heard the motor stopped: the chip stops the pass when
nobody reads its buffer. Off, on, `eject` four times (each the inch-out move,
0x101 read d0 at the start each time) brought the holder out; the fourth read
gpio = 01 before it and 08 became 44 on the interrupt endpoint (the scanner's
button?).

Half resolution (the editor's Sensor choice, written 2026-12-11, not run on
the scanner): the normal pass at 3600 dpi, then each pair of lines averaged
(`wide.halve`, floats before the rounding) into a pass of 1800 dpi (18110
lines, the last one black); the export of a pass at 1800 dpi averages the pixel
pairs across too, so a pixel of the picture has the light of eight sensor
pixels. Frames are joined at 3600 dpi as normal and halved before they are laid
into the pass; they add up on the last half resolution scan of the film only.

On the scanner the same evening: frames 1 and 2 in half resolution, exposure 1,
one chain (move 1.2 s, passes 30.5 s each, return 4.9 s; 72 s with the
calibration and the join), pass.raw of 18110 lines. Against the normal chain
of an hour before made 2x2 in software, frame 1 has the same noise (blocks of
32: red 1.01, green 0.98, blue 1.00): half resolution is the normal scan made
smaller, no more light reaches a given area of film. Measured at each scan's
own pixels the blocks of half resolution read more (red 1.24, green 1.13, blue
0.99), a block of 32 covering four times the film and so more of its texture.

After this the editor's Resolution and Sensor became one choice (the owner,
2026-12-11): Ultra 7200 dpi (speed 1, both rows kept, 7200 along), 3600 dpi
(both rows averaged), 1800 dpi (half resolution), for the strip and the frames
alike. The fast passes of one row at 1200 and 1800 dpi
left the page (`scan --dpi` keeps them). An ultra pass at 3600 along gave
nothing in a picture: frames.picture_steps averages the pixel pairs across to
square pixels of 3600 dpi, the same as the normal scan.

Frame by frame at 7200 (written and run 2026-12-11): `framescan.chain_sweeps`
takes the frames' lines at 7200 and sends each fast move to a whole line of
3600 (a pass after a move begins at an even line); `FramePasses` and
`WideFramePasses` take dpi 7200 with eighth steps, as the whole pass; the join
of OptiScan (`optiscan/picture/merge.py`) reads lines of 10368. On the scanner, through
the editor: frames 1 and 2 at exposure 1 in one chain, frame 2 with OptiScan
(4.9 and 10.9). Passes 61.1 s, 61.0 s (the chain: stop with 0x101 = d0, the
next from there, return 4.9 s), 299.2 s and 665.5 s (each after a move of
3.0 s, return 5.2 and 5.7 s); about 20 minutes in all. The first eighth-step
passes at 7200 on the scanner. The three passes of frame 2 joined: noise of
the dense film 0.43, 0.42, 0.37 of the first pass alone (red, green, blue).
pass.raw of 72437 lines of 10368 pixels; the frames open on the cut table at
10224 x 6986. The four frame-N-sensor.raw (678 MB each) are kept, as for every
ultra pass. On the first open of a fresh pass of 4.5 GB in the simulation the
page lost requests while the server built its caches, and its tabs did not
answer until the page was loaded again; on the scanner it opened.

The whole strip at 7200, sensor speed 1, eighth steps, exposure 1, from the
editor the same evening (`local/scans/20261211-215410`): the pass about 6.5
minutes (data from 21:54:28 to 22:01:01), the holder home, the rows joined in
30 s; pass.raw and sensor.raw of 72437 lines of 10368 pixels (4.5 GB each),
row distance 4 lines. All six frames found (windows of 10190 to 10211 lines)
and opened on the cut table (frame 1: 10198 x 6985). The first whole pass at
7200 in eighth steps and the first at sensor speed 1 at 7200.
