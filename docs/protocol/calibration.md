# Image data and calibration

How the lines of a picture arrive, and how the scanner is set before a pass: the levels of the converter, the dark and white lines, the shading table, the lamp.

Part of the [protocol notes](../protocol.md); the marks in square brackets that say where a statement comes from
are explained there.

## Image data

Worked out offline from the scan in `captures/2026-12-06-usbtrace-3600` (start at
t = 40.668 s) and the bulk data stored with it. **[trace]**

Geometry registers written before the start, names as in SANE's GL124:

| Register | Value | Meaning |
|---|---|---|
| 0x82-0x84 STRPIXEL | 35 | first pixel |
| 0x85-0x87 ENDPIXEL | 5219 | so 5184 pixels per line |
| 0x25-0x27 LINCNT | 36219 | lines |
| 0x2c-0x2d DPISET | 1200 | with 0x05 = 40 |
| 0x7d-0x7f LPERIOD | 14000 | |
| 0x04 | 42 | 16 bit |
| 0x01 | 23 | scan, shading applied in the chip (DVDSET); the calibration scans use 03 |
| 0x02 | 30 | motor power and AGOHOME |
| 0x03 | 30 | lamp on |

The data is read in requests of 497664 bytes (`0x82` descriptor, address
0x10000000, then bulk IN on endpoint 0x81) about every 90 ms; 2263 full requests
and one of 342144 bytes: 1 126 555 776 bytes = 36219 lines x 31104 bytes, to the
byte.

Line format:

- 5184 pixels, each three samples, each a little-endian unsigned 16-bit number
  (31104 bytes per line). The first 31 pixels are covered (dark).
- The three samples of a pixel come from three sensor rows that see the film
  12 lines apart: sample 0 sees a given place 24 lines after sample 2, sample 1
  12 lines after. The vendor config has `LineSpace = -24` at `UnitDPI = 7200`.
  Shifting the samples by 24, 12 and 0 lines removes the colour fringes
  (`tools/vendor/scandata.py`, picture in `scan-head-preview.png`).
- Sample 0 is red, sample 1 green, sample 2 blue (`PixelBGR = 0` in the config).
  Checked on a full pass of a colour negative: the orange film base comes out
  orange, and the vendor's pictures match channel for channel.

One pass covers the whole holder. 36219 lines at 3600 per inch are 255 mm; the
vendor application cut six pictures of 4926 x 3456 pixels (16 bit, 3600 dpi) out
of that pass. Across, 5184 pixels are 36.6 mm, of which 3456 are kept.

The first recording kept only the first 64 MB of image data (1888 lines, the
leading edge of the holder). The second, `captures/2026-12-07-full-strip-3600`
(`OPTISCAN_TRACE_KEEP_MB=2048`, colour negative scanned in the application's
positive mode), has the whole pass; its 1.1 GB of bulk data is not in the
repository. Same geometry: 5184 pixels, 36219 lines. **[trace]**

Compared with the six TIFF files the application saved from that pass:

- A saved picture is the raw pass transposed: picture x = line number, picture
  y = pixel number, no mirroring. Picture 1 (4945 x 3468) starts at raw line
  3625, pixel 936 (lines counted after the colour shift).
- The six pictures start near lines 3624, 8992, 14352, 19720, 25080, 30456: a
  step of about 5366 lines, the 38 mm frame pitch of 35 mm film. All start at
  pixel 936-952 and are 3468 pixels high; widths vary by a few pixels (4932 to
  4945), so the application finds the frames in the image.
- Fine detail matches (correlation 0.96-0.995 per picture at 1/8 size, 0.99 at
  full size for picture 1). The values are not the raw ones: the application
  applies a separate tone curve to each channel, close to a power law (for
  picture 1 about raw^0.71 for red, raw^1.05 for green, raw^1.5 for blue), and
  a 3x3 matrix fits worse than those curves. With the curve taken out, 1-3 % of
  the signal is left unexplained, about the size of the pixel noise. How the
  curves are chosen is not worked out; that is the application's own processing
  and not part of the scanner protocol.

The holder itself shows in the data (green, middle of the line, same pass): its
bars read about 620, film 3400 and more, open light before the first bar 65535.
The six windows are lines 3545-8661, 8917-14025, 14293-19398, 19672-24764,
25046-30130, 30408-35494 (after the colour shift) and pixels 942-4432: about
5100 x 3490, with bars of about 260 lines between them. The vendor's pictures
start 35-80 lines inside these windows. The leading edges of the holder (lines
about 550, 950, 1810) lie within 9 lines of each other in the two recordings,
so a loaded holder comes to rest at the same place. `optiscan/film/frames.py` cuts the
windows, looking for each edge within 120 lines (60 pixels) of these places,
and writes them as 16-bit TIFF with the raw values (`optiscan/core/tiff.py`); no tone
curve, no inversion of negatives.

## Calibration

Before every scan the driver calibrates with the holder loaded; the sensor then
looks past the leading edge of the holder at open light. Steps as seen in both
scan traces (times of `captures/2026-12-07-full-strip-3600`), all with
`0x0f = 01` and reg 0x01 = 03 unless noted. **[trace]**

| t, s | Pixels x lines | Lamp (0x03) | Front end | What it gives |
|---|---|---|---|---|
| 34.89 | 512 x 1 | 30 on | gain codes 0, offsets +128 | level at one offset |
| 34.96 | 512 x 1 | on | offsets +255 | level at another: slope of the offset DAC; coarse offsets set (here +3, -7, -4) |
| 35.05 | 5184 x 1 | on | gain codes 0 | white level; gain codes set (here 47, 37, 43) |
| 35.12 | 512 x 1 | on | offsets +128 | as the first pair, |
| 35.19 | 512 x 1 | on | offsets +255 | now with the gains: offsets set again |
| 35.57 | 5184 x 128 | 20 off, after 0.3 s | offsets 17, 22, 20 | dark lines |
| 36.39 | 5184 x 128, 0x01 = 23 | 30 on | offsets 26, 34, 30 | white lines, taken with the dark table loaded |

Front end: three gain registers (address 2, 3, 4, six bits) and three offset
registers (5, 6, 7, nine bits, bit 8 = minus), written through 0x51/0x5d/0x5e.
Gain code G gives 6 / (1 + 5 (63 - G) / 63): codes 47, 37, 43 are 2.64, 1.96,
2.32, the numbers the driver stores as `Output - AnalogAutoGain_3600`. That
formula is the one of Analog Devices' AD9826 family.

### From levels to codes

`optiscan/plustek/chip/afe.py`, `tests/driver/test_afe.py`. Read from the vendor driver decompiled
with Ghidra (`tools/ghidra/DecompileByName.java`; the C output is in
`local/ghidra/c/`, not in git) **[mac]**, and it reproduces every front-end
code of both scan traces exactly **[trace]**. Not yet run on the scanner by our
code. (It ran on 2026-12-07: ["Whole session"](session.md#whole-session).)

How a calibration line becomes a level:

- Black, `CScan::ScanDark`: per channel the mean (integer) of the covered
  pixels at the start of the line, config `OpticalBlack` = "5,17": 17 pixels
  from the fifth. The lamp stays on; these pixels are dark anyway.
- White, `CScan::ScanWhite(…, 4)`: per channel the largest mean (integer) of
  four neighbouring pixels, blocks counted from pixel 0.

Steps, in the order of the table above (`CScan::Calibration` calls
`ZeroOffset`, `MaximizeGain`, `DarkShading`, `WhiteShading`):

1. `ZeroOffset`: gain codes 0. Black at offset 0x80 (`MinRefDAC`) = b0, at
   0xff (`MaxRefDAC`) = b1. `SetRefDAC` keeps diff = b1 - b0 (1 if zero).
   `AdjustOffset(-b1)`: offset = 255 + (-b1 x 127) / diff, C integer division,
   clamped to +-255; a negative offset is written as 0x100 + magnitude. Trace:
   b0 2544, 2642, 2583, b1 5112, 5117, 5068 give +3, -7, -4.
2. `MaximizeGain`, white line with these offsets and gain codes 0: gain =
   `LINEGAIN` / white (0x14000 = 81920 for all three), code =
   int(75.6 - 75.6 / gain) clamped to 0..63 (`CAfe::Gain(double&)`, type 1).
   Trace: white 30990, 41294, 34843 give 2.643, 1.984, 2.351 and codes 47, 37,
   43. The target is above full scale, as with the shading table.
3. `MaximizeGain` goes on: the black pair of step 1 again, now at the new
   gains; the same formula gives the offsets that bring black to zero (trace:
   +3, +3, +4) and a new diff per channel (6827, 5060, 5990).
4. `DarkShading`, before its dark lines: `AdjustOffset(LINEDARK)`, offset +=
   0x300 x 127 / diff: +14, +19, +16, so 17, 22, 20. The lamp goes off, motor
   power off, 0.3 s wait.
5. `DarkShading`, after them: `AdjustOffset(PIXELDARK)`, offset += 0x200 x 127
   / diff: +9, +12, +10, so 26, 34, 30. These stay for the white lines and the
   scan. (For a CIS sensor the driver adds the largest dark entry to
   `PIXELDARK`; for this scanner that term is zero.)

Other things read on the way:

- Front-end type: `CAfe::AfeIs` reads reg 0x0a; top bits 01 (start-up writes
  0x0a = 48) select type 1, or 3 if the config sets `HT8236`. Type 3 differs
  only in its top gain (5.85 instead of 6).
- The config has no `ADInputRange`, so `AdjustOffset` uses the measured diff.
  With it the step would be delta x range[1] / (gain x range[0] x 256).
- `CAfe::MeasureOffset(level)` (level x (InputRng + 1) x 5.0 / (192.0 x gain))
  is not what gives the steps of 4 and 5: its results are one count too high.
- `WhiteShading` calls `CAfe::AdjustGain(percent)` with `POSTGAIN` (100, 100,
  100): no change for most codes, but on a third owner's 135i it wrote the red gain once more a step lower after the
  white lines (30 to 2f, 33 to 32; 2026-12-20, `journal/2026-12-21/135i-jlwilliamsomaha.md`): it rounds down for
  some codes. Ours does not send it. It logs `PreLineAutoGain` / `PostLineAutoGain`.
- `SetDarkShading` writes dark + config `AddDark` and gain 0x4000 (0x2000 if
  the chip's GAIN4 bit is clear), then `SmoothDarkShading` if
  `PixelDarkFilter` asks for it.
- Each sample of the 128 dark or white lines is reduced by a trimmed mean
  (config `PixelDarkFilter` and `PixelGainFilter`, both "128,16,16"): the 16
  largest and the 16 smallest values are dropped, the other 96 averaged,
  rounding down.
- Not read: `CScan::NegativeCalibration`.

Shading table (`optiscan/plustek/chip/shading.py`, `tests/driver/test_shading.py`): uploaded to
0x10014000 after the dark lines and again after the white lines.

- One entry per sample of the line, in line order: dark, gain, both
  little-endian uint16; 15552 entries. The chip computes
  (raw - dark) x gain / 0x4000.
- On the wire, blocks of 512 bytes: 126 entries and 8 ignored bytes. The `0x82`
  descriptor announces 0xf6d8 bytes (123 blocks and 54 entries); the driver
  sends 124 whole blocks (62976 + 512 bytes).
- First upload: dark = the trimmed mean of the 128 dark lines (above), every
  gain 0x4000.
- Second upload: same dark; gain = min(floor(0x4000 x target / white), 0xffff),
  0xffff where white is 0; white = the trimmed mean of the 128 white lines
  (which the chip has already corrected with the first table), target =
  `PIXELGAIN` of the mode (0x14000 for red and green, 0x15000 for blue). The 31
  covered pixels at the start of the line come out as 0xffff. Computed from the
  lines of the two recordings, both tables of both come out equal to the
  driver's, entry for entry (`shading.level`, `dark_entries`, `final_entries`).
- The target is above full scale (1.25 and 1.31 times), so open light clips at
  65535 and film, which is darker, uses the range.

### What the vendor's levels leave uncorrected (2026-12-07)

Measured on our scans of 2026-12-07 (`local/scans/`, not in git). **[hw]**

- With `LINEGAIN` above full scale the 128 white lines are cut off at 65535
  (mean 65140 with the dark table applied, no noise), so every gain entry of
  the table is the same: the table corrects the dark level only. On film the
  light falls by 4 to 7 % from the middle of a window to its edges, the same
  profile as in the one white line taken at gain code 0, which is not cut off.
- The balance of the channels rests on the gain codes alone, in steps of about
  2 %: two scans of the same strip an hour apart differ by 3.5 % in red and by
  0.1 % in green and blue.
- A colour negative uses little of the range: film base 47000, 22000, 12800
  (red, green, blue), densest places 7500, 3000, 1650.

What `scan` does by default (not a vendor setting; `--vendor-levels` gives the
vendor's; the runs below were made with it as the flag `--flat`): `LINEGAIN`
0xc000, for film. The white
lines stay below full scale, so the table gets its gains; what the gain codes
no longer give, the table gives.

Run once with the vendor's `PIXELGAIN` as the level of the table, on the strip
of the two earlier scans put in the other way round: gain codes 27, 12, 22, white lines 47100 to 48000,
pass and return as always. The film base, which fell by 6 to 8 % towards the
edges of a window, now falls by 2 %. But the pictures came out darker, film
base 38700, 17800, 10650 against 47900, 21600, 12550: with the vendor's levels
open light is raised twice, by the gain codes to 1.25 of full scale and by the
table (white lines all 65535, level 0x14000) by 1.257 more. The level of the
same pictures, turned round and laid over each other (correlation 0.98 to
0.99), are 3 to 5 % brighter at both edges of the window than in the earlier
scans, relative to the middle, and 0.84, 0.87, 0.91 times as bright in red,
green and blue: the vendor's levels do not bring the three channels to the
same white (gain codes in steps, taken from the brightest four pixels). The
level of the table is therefore now `PIXELGAIN` x 1.25 (0x19000, 0x19000, 0x1a400; entries
about 2.2 x 0x4000, up to 2.9 at the ends of the line; the limit is 4).

Run once with that level, the strip the first way round again: gain codes 27,
12, 22 as before, film base 47100 to 49900, 21800 to 22900, 13100 to 13600 in
the six windows, nothing cut off. The same pictures against

- the first `--flat` scan (turned round): 1.249, 1.259, 1.24 times as bright
  in red, green and blue, for the 1.25 asked, and within 0.8 % of each other
  from one end of the line to the other, though every place of the film was
  seen by other pixels. The light is even and the channels keep their balance
  from scan to scan (the vendor's levels gave 3.5 % in red);
- the scan with the vendor's levels: 1.05, 1.10, 1.15 times as bright, the
  edges of the window 3 to 5 % brighter relative to the middle.

`scan --open-light` (not a vendor setting): `LINEGAIN` and `PIXELGAIN` both
0xc000, three quarters of full scale, for a pass over an empty holder. Run
once: gain codes 27, 11, 21 (the vendor's levels gave 47, 37, 43), offsets 28,
36, 32 for the dark lines and 44, 57, 50 for the pass; pass 202.8 s, holder back
15.4 s, six windows found at their places. In that pass:

- white lines 47100 to 47300 before the table, nothing cut off; open light
  49000 to 49450 in all six windows;
- across a window the level stays within 0.4 % (the table now does its work);
  what is left from pixel to pixel is 0.08 % rms, the same pattern in every
  window, worst pixel 0.4 %. No dead or hot pixel: in the dark lines no pixel
  is more than 84 counts from its neighbours;
- from the first window to the last (3 minutes) red rises by 0.07 %, green
  falls by 0.2 %, blue rises by 0.3 %: the lamp is steady;
- noise of a pixel at 49000: 470, 400, 440 counts (1 %), in the dark 44, 35,
  41 at these gains (73, 58, 70 at the vendor's). The noise grows as the
  square root of the light: about 12 000 electrons per pixel at open light, so
  about 240 in the densest blue of a negative. Analog gain does not change the
  ratio; more light per pixel (a longer line period, several passes, or
  averaging neighbouring pixels) does.

#### The green streak of the vendor's scans (2026-12-08)

The author's scans by QuickScan Plus of 2026-12-06 (38 frames, negatives as
16-bit TIFF) carry a streak along the whole frame, in the positive a light
green line. Measured in them and in our passes; nothing sent to the scanner.
**[hw]**

- In the vendor's scans green is 4.0 % below red and blue in ten rows of the
  picture, 395 to 404, in 30 of the 38 frames, and in rows 385 to 390 in the
  others (the frame is cut a few rows differently); red and blue are within
  0.5 % there. No other band of ten rows is beyond 0.45 %. (The mean of a
  row over blocks of 256 lines, green against the mean of red and blue, the
  ten rows against 30 on either side, the median over the blocks and over
  the frames.)
- On the sensor these are pixels 1343 to 1352, the green row alone. The one
  white line taken at gain code 0, which is not cut off, has green there
  3.9 % and 4.9 % below its neighbours in two scans, red and blue within
  0.4 %. What sits on those ten pixels (dust, a flaw of the filter) is not
  known; it is about 70 um wide on the film.
- The vendor's levels cannot see it: its 128 white lines are cut off at full
  scale, 64923 at those pixels against 64919 beside them, so the table gets
  the same gain there as everywhere. Our two passes made with the vendor's
  levels (`20261207-113606`, `20261207-123550`) have the streak as the
  vendor's scans do, 4.2 % in green.
- With our default levels the white lines stay below full scale and show it
  (43830 against 45825, 4.35 % down, in `20261208-flip-7200`), the table
  takes it out, and on film the ten pixels are within 0.04 to 0.13 % of
  their neighbours in every pass since `20261207-125411`. `--vendor-levels`
  brings the streak back.
- No dead or hot pixel in any of the passes. What is left along the holder
  with our levels is 0.2 % rms of the level, the worst pixels about 1 %,
  mostly in blue, and it goes more with the film than with the sensor (the
  streaks of two passes are alike 0.3 to 0.6 with the film the same way up,
  0 to 0.26 with it turned over). `tools/passes/stripes.py` measures this and
  gives the factors that take it out; a colour of a pixel more than 5 % off
  is drawn from its neighbours instead. `tools/passes/positive.py` applies it by
  default, `tools/passes/cut.py` with `--destripe`.

### Dark lines at the line period of the pass (written 2026-12-07, run once that day)

The vendor's dark lines are taken at its own line period (`CAL_DARK` does not
write `LPERIOD`, which the scan set-up leaves at 14000), while our passes run
at 2 to 8 times that, and the dark current of a sensor grows with the
exposure. All that is measured so far: in the pass at exposure 2 the covered
pixels read 24 counts (before the table) more than at exposure 1 **[hw]**.

`Scan._dark_lines` in `optiscan/plustek/sequences/scan.py`, not a vendor sequence. For an exposure
above 1 the calibration goes:

- lamp off, the vendor's dark lines and the dark table, as always;
- for the exposure of the pass (frame by frame: for every exposure of the
  plan, shortest first) the dark scan again from its set-up: the clock block,
  `CAL_DARK`, the same offsets, then `7d 7e 7f` = 14000 x exposure, 128 lines
  with motor power off (`02 = 00`, `01 = 03`), read in one piece with the time
  limit raised by the length of the scan, then `7d 7e 7f` = 14000 again;
- lamp on, the white lines at the vendor's period, as always. The chip
  returns them less the vendor's dark table, so the gains of the table are
  what they were;
- the table for a pass: dark of its exposure, gain from those white lines.

At exposure 1 nothing is added and the transfers are the vendor's. Tested
against the model of the scanner in `tests/driver/test_framescan.py` only.

What a run will show: the commands print what the dark lines of each exposure
read above the vendor's per channel, and how long each dark scan took. 128
lines take 0.72 s x exposure plus about 0.06 s: `LPERIOD` does set the line
period of a scan with motor power off (["The sweep on the scanner"](exposure.md#the-sweep-on-the-scanner-2026-12-07),
2026-12-07 **[hw]**; `CAsic::SetSTEPNO` ties the step period to it for the
pass alone). The same run found no rise of the dark noise from 1 to 2.5
times the vendor's period. The blocks are stored as
`dark-lines-exposure-N.bin` beside `dark-lines.bin`.

#### The scan with these dark lines on the scanner (2026-12-07 18:29)

`optiscan scan` with film at the defaults (our levels, exposure 2, quarter
steps) after `start` and `load`; `local/scans/20261207-182902`. First run of
the added dark lines, and the first pass without the vendor's black level
(`PIXELDARK`), which the scan of 13:25 still had. **[hw]**

- Gain codes 27, 11, 21, offsets 26, 35, 32 for the dark lines and the pass.
- The second dark scan took 1.49 s (1.43 s + 0.06 s). Its lines read 2.7,
  1.8, 2.0 counts (red, green, blue) above the vendor's dark lines over the
  open pixels, and 15.7, 10.5, 11.5 counts over the covered pixels 2 to 28
  (577.0, 653.5, 701.9 against 561.3, 643.0, 690.4), before the table.
- The pass: 405.6 s, 36219 lines, six windows, holder back 15.5 s after the
  last data, then 0x01 = 22, 0x02 = 30, 0x03 = 20, 0x101 = f8. The quit move
  took 0.915 s; after it 0x02 = 18, 0x31 = 77, 0x32 = 9f, 0x33 = 8e,
  0x101 = f8.
- Black in the pass against the scan of 13:25: the bars of the holder read
  30 to 170 on average (red 63 to 173, green 29 to 64, blue 28 to 46) where
  they read 590 to 770; the covered pixels have a median of 59, 31, 19 where
  they read 2199, 2111, 2051. Nearly all of that is the black level left
  out; the added dark lines move the table by a few counts, and these two
  scans cannot tell the two apart.
- Black now meets zero: on the bar between the second and the third window
  12, 28 and 38 % of the samples are 0, of the covered pixels about 40 %.
  Inside the six windows no sample is 0 (lowest 0.1 % of a window: 888 or
  more) and none is at full scale (highest 53366).
- Red on the bars stays above blue; whether that is light next to the
  windows was not looked into.

### Lamp brightness (read 2026-12-07)

From `CAsic::LampOn`, `CAsic::LampLowPowerSel`, `CGL126::XPASEL`,
`CGL126::MTLLAMP`, `CGL126::LEDCNT` and the symbol list. **[mac]**, **[cfg]**

- The driver switches the lamp with one bit, `LAMPPWR` (reg 0x03 bit 4);
  `XPASEL` (bit 5) picks the source. `LampOn` writes nothing else.
- It has one more setting, `LampLowPowerSel`: config `LampWarm` names a
  register and a mask, set for low power and cleared for full (`DarkShading`
  clears it). This model's config has no `LampWarm`, so nothing is ever
  dimmed: the lamp runs at what the board gives.
- No register for the lamp's current or duty cycle among the chip's
  accessors: `FASTPWM` and `MTRPWM` belong to the motor, `MTLLAMP` (reg 0x05
  bits 4, 5) and `LAMPTIM` to the lamp's time-out. `LEDCNT` is the low four
  bits of reg 0x5f (07 in the scan set-up); what it drives on this board has
  not been read.

So more light per pixel comes from the line period alone.

### The raised lamp current against the factory lamp (2026-12-11)

The same strip scanned frame by frame at exposure 3 (`scan --after-pass
--plan`) with the factory lamp (`local/scans/20261208-eighth-frames`) and
with R4 at its end and no blue LEDs (`local/scans/20261211-152412`); the
frames match at 0.955 (green, 32 x 32 blocks). Both passes shading-corrected
to the same level (frame means 26651, 13057, 7471 and 26179, 12883, 7281). **[hw]**

| | factory lamp | R4 raised | change |
|---|---|---|---|
| open light at gain code 0, vendor period (sweeps) | 29090, 38963, 32905 | 35819, 48048, 41449 | +23, +23, +26 % |
| max/min of the light along the line | 1.26 | 1.25 to 1.27 | none |
| S/N of open light (sweep, gain 0, period 100 %) | 102, 121, 109 | 113, 138, 124 | +11, +14, +14 % |
| gain codes of the frame scan | 7, 0, 0 | 0, 0, 0 | |
| fine texture on film (grain and noise), red, dense to thin | | | x0.89, 0.94, 0.90, 0.82 |
| fine texture on film, green | | | x0.95, 1.06, 1.02, 0.97 |
| fine texture on film, blue | | | x0.85, 0.93, 0.93, 0.89 |
| finest detail band (0.4 to 0.5 cycles a pixel) | | | red x0.88, green x0.93 to 1.00, blue x0.88 |
| longest unclipped exposure per colour (prescan) | 3.5, 5.9, 12 | 2.8, 4.7, 10.5 | 15 to 20 % shorter |
| frame at its exposure per colour | 589 s | 434 s | -26 % |

Fine texture: the standard deviation of a 4-neighbour high-pass in 32 x 32
blocks, the medians of blocks binned by the factory scan's level (lowest
tenth, to the median, to nine tenths, above), frames 1 to 6. Detail band:
the square root of the power ratio along and across the line, frames 2 to 4.
On film this texture is the grain and the scanner's noise together, and one
pass cannot tell them apart: the medians above are lower in red and blue, but
three 500 x 500 spots of frame 6 read 1 to 19 % more texture in the new pass
(high-pass over mean, red 4.47, 5.04, 5.34 % against 4.04, 5.07, 5.19 %), as
a sharper grain would. The scanner's own noise is the sweep's: S/N +11 to
14 %. No spot shows the change to the eye.

The raw frames keep the sensor's colour rows apart: red 12 lines before
green, blue 12 after, the same in both scans; the crops below take that off.

Crops at 100 % (600 x 600 pixels, 3600 dpi) of frames 2 and 1, the vendor's
QuickScan Plus TIFF of 2026-12-08 (`~/Documents/QuickScanPlus_Doc/`, 8 bit)
beside the two OptiScan scans; all three inverted the same plain way (white
of each frame from its 99.7th percentile, 0.5 to 99.5 % stretch, gamma 2.2),
no other processing. The specks are dust on the film, in all three. Both
OptiScan scans have the strip emulsion up (they match without a mirror, and
the scan of 2026-12-08 was emulsion up), the vendor picture emulsion down,
which this scanner does not hold in focus (["The film the other side up"](pictures.md#the-film-the-other-side-up-2026-12-07-2318)): its
softness against them is mostly the film's side, not the vendor's program.

![Frame 2, roof](../images/frame-2-vendor-factory-now.jpg)

![Frame 1, glass door](../images/frame-1-vendor-factory-now.jpg)
