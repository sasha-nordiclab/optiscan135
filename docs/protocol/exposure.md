# Exposure, gain and noise

How long a line is exposed, for all colours or for each, where the sensor stops being linear, how much of the noise is the scanner's, and joining a short exposure with a long one.

Part of the [protocol notes](../protocol.md); the marks in square brackets that say where a statement comes from
are explained there.

## Longer exposure in the vendor driver (read 2026-12-07)

From `CScan::StartScan1`, `CAsic::AdjustTG` and `CAsic::SetSTEPNO`. **[mac]**

- The exposure of a line is the line period, `LPERIOD` (14000 in the pass).
  The chip class of this scanner has no `TGTIME` (its accessor always answers
  0). The exposure registers 0x8a to 0x92 are used for CIS sensors, and for a
  CCD only with `TGMODE` other than 0, which the vendor leaves at 0 for this
  model ("Exposure per colour" below).
- After the calibration, before the pass, `StartScan1` can lengthen it in two
  ways. Config `POSTTG` (per cent, here 100, 100, 100): `LPERIOD` x the
  smallest of the three / 100. Or, if config `MultiExposure` is not 0 (here it
  is 1) and the application asked for n extra exposures (a byte of the scan
  request): `LPERIOD` x (n + 2), logged as `Org_Exposure_LPERIOD` and
  `MultiExposure_LPERIOD`. Nothing else is measured again: gain codes, offsets
  and shading table stay as the calibration at 14000 left them.
- `StartMove` then calls `SetSTEPNO`, which takes the step period of the pass
  from the new `LPERIOD` (x ydpi / (MotorDPI << step select)), so the holder
  moves slower by the same factor; `LINESEL` is worked out from `LPERIOD` too.
- Whether QuickScan Plus ever asks for this is not known; no recording has it.
- `SetBUFSEL` (reg 0x2b) follows too: ((the periods of the table up to STEPNO
  + `LPERIOD`) / `LPERIOD`) lines x 31104 bytes, in units of 0x2000 rounded
  up. For the vendor's pass that is 0x10 and STEPNO 3, as recorded.

`scan --exposure N` (then N = 2, 3, 4; now any number from 1 to 8, and eighth steps instead of quarter steps:
[driver.md](../driver.md)) does this with our levels:
`LPERIOD` 14000 x N for the pass only, the scan table with the step period x N
(quarter steps: 7000, 10500, 14000 ticks), STEPNO and FASTNO 2, reg 0x2b = 04,
and the level of the shading table divided by N, so that the pictures stay as
bright while each pixel gets N times the light. For N = 3 and 4 the gain codes
aim at half of full scale. It is for negatives: with the levels of
2026-12-07 the film base lets through 47, 22 and 13 % of the open light (red,
green, blue), and what lets through more than about 1 / N is cut off.

Run once with N = 2, 2026-12-07, on the strip of the scans before it **[hw]**:
pass 405.6 s (twice 202.8), holder back 15.5 s, six windows at their places,
nothing cut off. Against the scan with N = 1 made just before, same pictures
laid over each other (correlation 0.98 to 0.995):

- value = 1.00 to 1.01 x the value at N = 1, minus 450 to 530 counts. The
  sensor is linear at twice the exposure. The constant is the black level the
  vendor adds after the dark lines (`PIXELDARK`, 0x200 before the table): the
  table multiplies it by its gain like everything else, 2.1 to 2.3 here, so a
  pass carries about 1100 counts of black at N = 1 and half of that at N = 2,
  and more at the edges of the line than in the middle. By the offset codes
  the black level is raised by 485 to 511 counts before the table; the covered
  pixels of the pass read 500 to 530. With our levels the scan now leaves that
  step out (offsets of the dark lines kept for the white lines and the pass),
  so that black is what the dark table takes away; run 2026-12-07 18:29, the
  bars of the holder read 30 to 170 (["The scan with these dark lines on the
  scanner"](calibration.md#the-scan-with-these-dark-lines-on-the-scanner-2026-12-07-1829));
- the covered pixels read 24 counts (before the table) higher: little dark
  current;
- noise: the floor of the spectrum above 60 line pairs per mm is 1.19 to 1.26
  times lower. In even patches of the picture the noise falls from 3.3, 4.2,
  5.8 % to 2.7, 3.6, 5.0 % (red, green, blue) where the film is dense and does
  not change where it is thin: there the grain of the film is what is seen.

## An exposure between the whole ones (written 2026-12-09, run once that day by `frametest`)

The vendor's MultiExposure is a whole number. Nothing in its arithmetic needs
that: the line period, the step period of the scan table, STEPNO, BUFSEL and
the level of the shading table all follow from the line period
(`scan.exposure_ticks`, `scan.divided`). An exposure such as 2.5 is taken as
the nearest line period that is a multiple of 16 ticks (2.5 gives 35008 ticks,
2.5006 of the vendor's), so that the step period stays a whole number of ticks
for a line in eighth steps at 3600 and 7200 lines per inch and the holder
moves exactly a line per line. The whole exposures give the periods they
always gave. The dark lines at the line period of the pass are taken for the
number in between as for a whole one (`dark-lines-exposure-2.5.bin`).

On the command line: `scan --exposure 2.5`, `scan --plan ... --exposures
2.5,3,3,...`, `frametest --exposures 2,2.5,3,3.5`. The editor still offers 1,
2 and 3. What the sweep of 2026-12-07 showed is only that LPERIOD holds
between the whole periods with the motor off; a pass with the motor at such a
period has not been made. To read from the first trial (`frametest` with
whole and in-between exposures of the same lines): the level against the
exposure, the shift along the film between the passes, and the noise.

The trial (2026-12-09, `frametest --after-pass --exposures 2,2.5,3,3.5,4,4.2`,
`local/scans/20261209-fraction-frametest`, gain codes 0,0,0, started from the
state a whole pass leaves): all six passes ran and the holder came home after
each. The passes took 17.9, 22.4, 26.9, 31.4, 35.9 and 37.7 s for 1600 lines,
in proportion to the exposure. The dark lines at the period of the pass rise
evenly with it (+2.2 counts at 2, +3.6 at 2.5, +4.8 at 3, +5.9 at 3.5, +7.2
at 4, +7.5 at 4.2, red). Against the pass at 2 every other pass lies 0 lines
and 0 pixels off (likeness 0.984 to 0.997), the in-between ones no worse than
the whole ones. The level, which the table should hold, rises by 0.7 % at
2.5, 1.1 % at 3, 1.7 % at 3.5 and 2 to 2.6 % at 4.2: the same slow rise the
whole exposures showed on 2026-12-07, with nothing particular to the numbers
in between. Nothing was cut off up to 4.2; the thinnest film of this frame
reads red 46600 where the converter ends at 55000, so red has room up to
about 4.9 here. Not tried: a whole pass and a pass at 7200 at such a period,
and the pass at sensor speed 1.

## Exposure per colour (read 2026-12-07, tried once that day)

With one exposure for the three colours a colour negative fills the
converter unevenly: the film base lets through about 0.48, 0.22, 0.12 of open
light (red, green, blue; strip of 2026-12-07), red sets the exposure, and
blue gets a quarter of the light it could take. Gain codes do not help (the
noise grows with them). The chip has a way to expose each colour for its own
time. From `CAsic::AdjustTG`, `CScan::StartScan1`, `CAsic::MinTG`,
`CGL126::TGMODE`, `CGL126::EXPR`, `CGL126::EXPDMY`. **[mac]**

- `TGMODE` is bits 6 and 7 of reg 0x17 (the vendor's value of the register is
  0c: `TGMODE` 0). `EXPR`, `EXPG`, `EXPB` are three bytes each at 0x8a, 0x8d,
  0x90; `EXPDMY` is two bytes at 0x88 (the vendor's tables write 0005).
- `AdjustTG` with `TGMODE` 0 scales `LPERIOD` alone (the branch this model
  takes). With `TGMODE` other than 0 and a CCD: exposure of a colour = its
  present exposure (`LPERIOD` - its register) x per cent / 100; new `LPERIOD`
  = `MinTG` + the longest of the three; each register = `LPERIOD` - the
  colour's exposure. So a colour is exposed for the line period less its
  register, and no register is below `MinTG` = (0x1580 << `DPIHW`) / sensor
  speed = 5504 here. With `TGMODE` 2 it also writes `EXPDMY` = `MinTG` / 256.
- `StartScan1` goes this way when config `MULTITG` is above 2 (or above 0
  with a flag of the scan): `LPERIOD` += the largest of the three registers,
  `TGMODE` = `MULTITG` % 2. Here `MULTITG` is 0 and `POSTTG` 100, 100, 100.
- The driver's `_TGMODE` does nothing for chips whose number is below 0x607.
  This scanner's is not below: the same test in `StartScan1` picks between a
  16-bit and a 24-bit `LPERIOD`, and the recordings write three bytes.

Not known: whether this sensor has a shutter per colour at all and whether
the board wires it. That the vendor's config leaves it off says nothing
either way (the trial below found that it has one). The trial that tells,
`calibrate --channel-exposure R,G,B` (`optiscan/plustek/sequences/calibrate.py`, run once): right
after the vendor's white line
(unit gain, motor power off) the registers are set for the given per cent
with the line period left at 14000, so that nothing can run past full scale,
`17 = 4c`, one more white line, then `17 = 0c` and the registers back to 0.
With a shutter the line comes out at 0.607 x per cent / 100 of the first in
each colour, without one at 1 (at the time of the trial the code wrote the
three registers in the wrong order of colours; see the trial). `optiscan meter` and `prescan` print the per cent
that would bring the film base of the three colours to one level (24, 54, 100
for that strip: blue would get 4.1 times the light, green 2.2 times).

If the sensor has none, what is left with this lamp is a pass per colour,
each with its own line period, one channel taken from each.

### The trial on the scanner (2026-12-07 18:51)

`calibrate --channel-exposure 24,54,100` after `start` and `load`, empty
holder, lines in `local/captures/calibrate-20261207-185145-tg`. One line with
one set of values. **[tried]**

The command wrote 11961, 9413, 5504 to 0x8a, 0x8d, 0x90 and printed the
level of the whole line against the vendor's white line: 0.593, 0.862, 0.969.
That mean mixes two parts of the line and tells nothing. Pixel by pixel:

| channel | register written for it | level against the vendor's line | step at pixel |
|---|---|---|---|
| red | 11961 | 0.594 all along | none |
| green | 9413 | about 1.0 before the step, 0.305 after | 918 |
| blue | 5504 | 1.1 falling to 0.86 before the step, 0.131 after | 3431 |

- The sensor has a shutter per colour and the board wires it: each channel
  comes out at its own level.
- The registers are in the other order of colours than the code assumed. The
  levels 0.594, 0.305, 0.131 are near the 0.607, 0.328, 0.146 of the three
  registers 5504, 9413, 11961: the register at 0x8a is blue's, the one at
  0x90 is red's (in the order of channels of our data).
- Each level is below (period - register) / period by 0.013 to 0.023, that
  is 180 to 320 counts of the period of 14000.
- The pulse of two channels fell inside the readout of the line. Taking the
  step to stand where the register is (9413 at pixel 918, 11961 at pixel
  3431), the 5184 pixels are read from about count 8480 to count 13740 of
  the period, 1.01 counts a pixel. The register 5504 is before the readout
  starts, and that channel is even all along.
- In the line with the steps the covered pixels 1 to 30 of green and blue
  read 24000 to 28000 in place of 50 to 100, and one pixel at each step
  reads far above its neighbours (39452, 35754).
- What the pixels before a step hold (near the vendor's level, not the
  shortened one) is not explained.

What follows, not tried: at the vendor's line period a register must stay
below about 8480 to keep its pulse out of the readout, so a channel can be
exposed for 0.39 to 0.607 of the period, and two channels can differ by 1.5
times at most; the film base wants 4.1 times between blue and red. Where the
readout sits in a longer period is not known. If it stays at the same counts
from the start of the line, a period of 28000 leaves any register from 13740
up free.

The scanner was left as after a plain `calibrate` (`0x01 = 02`, `0x02 = 00`,
`0x03 = 20`, `0x101 = d8`); the two dark lines after the trial line read as
usual.

After the trial the command was changed (2026-12-07): it
writes blue's register at 0x8a and red's at 0x90, says before sending
anything which registers are inside the readout (8480 to 13740, the estimate
above), and prints the level against the vendor's line in eight sections of
the line in place of one number. On the line of this trial the sections read
0.594 all along in the first channel, 1.007, 0.521, then 0.305 in the second,
1.107 falling to 0.876, 0.317, then 0.131 in the third.

### The trial again, registers before the readout (2026-12-07 19:08)

`calibrate --channel-exposure 70,100,100` with the changed command, empty
holder, lines in `local/captures/calibrate-20261207-190837-tg`. Registers for
red, green, blue 8053, 5504, 5504, all below 8480. One line. **[tried]**

| channel | register | expected | level against the vendor's line, eight sections |
|---|---|---|---|
| red | 8053 | 0.425 | 0.409 to 0.410 |
| green | 5504 | 0.607 | 0.595 to 0.597 |
| blue | 5504 | 0.607 | 0.594 to 0.595 |

- No step in any channel; the covered pixels read 47, 78, 77 against 41, 80,
  80 in the vendor's line.
- The channel given the shorter exposure is the one that came out shorter:
  the order of the registers (blue's first) holds.
- A register of 8053 is before the readout, as the estimate of 8480 said.
  How close to 8480 a register may come was not tried.
- Each channel is below (period - register) / period by 0.011 to 0.015, about
  170 to 210 counts of the period, as in the first trial.

So at the vendor's line period the exposure of a channel can be set between
0.39 and 0.607 of the period without harm to the line. Where the readout sits
in a longer line period is the next thing to find out; the command has the
vendor's period fixed and cannot try it yet.

After this run reg 0x33 read 2e, after the first trial 0e; the other
registers were as after any `calibrate`. What bit 5 of reg 0x33 says is not
known.

## Planned (2026-12-07, not written)

Colour and noise by what the scanner itself can do:

1. Dark lines of the calibration at the line period of the pass: written,
   see ["Dark lines at the line period of the pass"](calibration.md#dark-lines-at-the-line-period-of-the-pass-written-2026-12-07-run-once-that-day).
2. Lamp drift over a pass, measured from stored passes: dropped
   (2026-12-07). In the pass over an empty holder the lamp was steady.
3. Two passes of a frame, a short and a long exposure, joined: the long one
   wherever it stays inside the converter's range. Waits for the trial of the
   exposure per colour and for a check on the scanner that two passes of a
   frame fall on the same pixels.
4. One driver for the OpticFilm 135 and the 135i (`07b3:1436`), if it can be
   done (backlog, 2026-12-07). The vendor's driver is one binary for both and
   their settings files share the register tables; what the 135i adds is
   listed in ["The 135i in the vendor driver of 2025"](opticfilm-135i.md#the-135i-in-the-vendor-driver-of-2025-read-2026-12-07). Nothing of the
   135i can be tried here: there is no 135i to try it on. Written
   2026-12-07, the groundwork only (`optiscan/plustek/models.py`): the driver finds
   either model on USB and names it in `status`; on a 135i every other
   command stops before its first transfer and the transport refuses writes,
   with no switch to lift that, since each sequence here is the one recorded
   from a 135. `models.resolve` works out the registers and named settings
   of a mode from the vendor's settings file; for the 135 it gives the
   start-up tables and the scan-mode table of the recordings (but for what
   the driver itself changes: bit 5 of reg 0x0b and the cleared exposure
   registers), and the same reading of the 135i's file is what the
   differences in `models.py` are checked against (`tests/driver/test_models.py`;
   those tests need the vendor's files, which are not in the repository).
   Left for when there is a 135i and a recording of it: its motor tables
   (`Motor/Curve` 30, 2500, 180), its levels, the start and load of its
   holder, the infrared pass.

## Trials on the scanner, in order (planned 2026-12-07; all six run that day, trial 3 twice)

The aim: for each channel the shortest exposure that still buys noise, with
the gain code that suits it, in place of one exposure and one calibration for
all three. Every run needs the owner's consent for that step, QuickScan Plus
closed, and the state the command checks for itself. Each trial says what the
next one is worth.

1. `sweep --gains 0,0,0 --gains 27,12,22 --gains 50,50,50`, after `start` and
   `load`; no motor, no film needed, half a minute. Then
   `python3 tools/trials/sweep.py <directory>`. Read from it:
   - the time of a block against 0.72 s x period / 100: does `LPERIOD` hold
     with motor power off. If not, the dark lines of trial 2 are taken at the
     vendor's period whatever is written, and that code has to go;
   - level per unit at codes 0, 0, 0: where it leaves 1.00. At 65535 it is
     the converter's end and unit gain gives all the range there is; below
     65535 with the noise falling a pixel is full, and the longest exposure
     of a channel is set by that level, not by the range;
   - S/N at the same period for codes 0, 0, 0 and 27, 12, 22: the same if the
     gain code does not matter at that light;
   - dark noise / gain (1, then 1.56, 1.19, 1.41, then 3.0 for code 50): the
     same in all three rounds if the converter adds no noise of its own. If
     it is higher at code 0, a weak channel gains from a higher code;
   - e/count: the electrons at each level.
   The lit blocks at code 50 are cut off and say nothing.
   Afterwards the scanner is switched off and on.
   Run 2026-12-07: `LPERIOD` holds, the gain code changes nothing in the
   noise, a pixel is full near 50000 counts at unit gain; see ["The sweep on
   the scanner"](#the-sweep-on-the-scanner-2026-12-07).
2. `scan` with film at the default exposure 2, after `start` and `load`: the
   dark lines at the line period of the pass. Read: the rise of the dark
   level the command prints and the time of the second dark scan (1.43 s if
   the period held), the pass as before (405.6 s, six windows), covered
   pixels and the bars of the holder nearer to zero than in the scan of
   2026-12-07 13:25.
   Run 2026-12-07 18:29: all as expected; see ["The scan with these dark
   lines on the scanner"](calibration.md#the-scan-with-these-dark-lines-on-the-scanner-2026-12-07-1829).
3. `calibrate --channel-exposure 24,54,100`, after `start` and `load`; no
   motor. Read the ratio it prints: 0.146, 0.328, 0.607 with a shutter per
   colour, 1 without. With a shutter, all three channels get their exposure
   in one pass; without, a pass per channel.
   Run 2026-12-07 18:51: the sensor has a shutter per colour, the registers
   are in the other order of colours, and the pulse of two channels fell
   inside the readout; see ["The trial on the scanner"](#the-trial-on-the-scanner-2026-12-07-1851) under "Exposure per
   colour". Run again at 19:08 with 70,100,100 and the order put right: even
   lines at 0.41, 0.60, 0.59 of the vendor's.
4. `frametest`, after `start` and `load`, film in the holder, about 9
   minutes; only if trial 1 found the sensor linear well past the level a
   film base reaches at exposure 4. Then `python3 tools/trials/frametest.py
   <directory>`. Read from it:
   - cut per pass: the longest exposure of each channel with nothing cut off
     (expected 4, 6, 12);
   - level against pass 1: 1.000 while the sensor is linear on film;
   - shift of the pairs: (0, 0) and equally alike moved or not, if two passes
     fall on the same pixels. That decides whether passes can be joined (one
     per channel, or a short and a long one);
   - the last table: per channel the shortest exposure within 10 % of the
     lowest noise. That is the exposure to use; a longer one costs time and
     gives little (where "x sqrt" falls below 1 the grain of the film is
     what is seen).
   Run 2026-12-07 19:15, 7 minutes: red is cut at exposure 6, green at 12,
   blue nowhere; the noise stops falling at about 6; two passes of the same
   lines are 1 to 3 lines apart. See ["The frame test on the scanner"](#the-frame-test-on-the-scanner-2026-12-07-1915).
   First time on the scanner for the move to a frame, a pass over part of
   the holder, the chip's return from there and exposures above 2: listen to
   the motor, above all at exposure 12 (a quarter step every 16.8 ms). If
   trial 1 shows that the converter adds noise, once more with
   `--gains` that bring the film base of each channel under the top of the
   range at its exposure.
5. `calibrate --sensor-speed 1` and `python3 tools/trials/sensorline.py`: 7200 per
   inch across or not (["Sensor settings the vendor does not use"](sensor-rows.md#sensor-settings-the-vendor-does-not-use-read-2026-12-07-speed-1-tried-once-that-day)). Run
   2026-12-07 19:30: 10368 pixels at the level of the vendor's line, the
   even ones pixels the vendor's line does not hold (["Sensor speed 1 on the
   scanner"](sensor-rows.md#sensor-speed-1-on-the-scanner-2026-12-07-1930)).
6. `scan --dpi 7200`: twice the lines along the holder. Started once
   2026-12-07 19:37 with no film in the holder and cut short with the power
   button after 2912 lines (`local/scans/20261207-193717`, not looked at);
   not run to its end. Run whole with film 19:46: 72437 lines in 811 s at
   the default exposure 2, six frames; above what 3600 lines per inch hold
   the pass has noise only (["The pass at 7200 lines per inch on the
   scanner"](passes.md#the-pass-at-7200-lines-per-inch-on-the-scanner-2026-12-07-1946)).

What is written once 1, 3 and 4 are known: the scan that gives each channel
its exposure and gain code (one pass with the chip's exposure per colour, or
a pass per channel joined), and a prescan that picks them for the film in
the holder.

## Gain codes against exposure: two trials (written 2026-12-07, both run that day)

The gain codes do not change the ratio of signal to noise at a given light
(["What the vendor's levels leave uncorrected"](calibration.md#what-the-vendors-levels-leave-uncorrected-2026-12-07): the dark noise goes with the
gain), but they set how long a line can be exposed before the converter's
range ends. At code 0 open light at the vendor's line period reads about
0.48, 0.63, 0.53 of the range (red, green, blue; from the codes 27, 12, 22
that bring it to 0xc000), and a colour negative lets through about 0.48,
0.22, 0.12 of that, so at unit gain the film base would fill the range at an
exposure of about 4, 6 and 12 to 14 times the vendor's: 2, 3 and 6 to 7 times
the light of the present pass (exposure 2 for all three). Worked out, not
measured. Not known: whether a pixel of the sensor runs full before the
converter does (the sensor is known to be linear up to 0.45 of the range at
unit gain, no further), and whether a channel far past the range disturbs
the others.

`optiscan sweep` (`optiscan/plustek/trials/sweep.py`), motor power off, no film needed, after the
holder load: for every set of gain codes (default 0, 0, 0 and 27, 12, 22) the
vendor's front-end calibration with those codes in place of its own, then 128
dark lines and 128 lit lines of open light at every line period (default 100,
125, 150, 175, 200, 250 per cent of the vendor's), read without the shading
table. About half a minute. `python3 tools/trials/sweep.py <directory>` gives per
block the level, the level per unit of line period (1.00 while everything is
linear), the noise of a pixel from line to line, lit and dark, and the
electrons a count stands for. It shows where the sensor or the converter
ends, whether `LPERIOD` holds with motor power off (the time of a block), and
whether the gain codes change the ratio of signal to noise at the same light.
Like `calibrate` it ends with reg 0x01 = 02, 0x02 = 00, 0x03 = 20.

`optiscan frametest` (`optiscan/plustek/trials/frametest.py`), on film: the scan frame by frame
with every pass over the same lines (default 1600 lines from line 3338, the
start of the first window) at gain codes 0, 0, 0, one pass per exposure of
`--exposures` (default 2, 2, 4, 4, 6, 6, 12, 12; 1 to 4, 6, 8, 12, 16 are
there), then the quit move. The passes take 7 minutes with the defaults,
moves and returns apart. `python3 tools/trials/frametest.py <directory>` gives for
every pass the share of each channel past the converter's range and the
level against the first pass, and for two passes with the same exposure the
shift between them and the noise in thin, middle and dense places of the
film. It rests on everything ["Frame by frame"](passes.md#frame-by-frame-written-2026-12-07-run-that-day-by-frametest-and-once-by-scan---plan) lists as not known, and on
exposures 12 and 16 (a quarter step every 16.8 and 22.4 ms); 12 ran on the
scanner 2026-12-07, 16 never.

Both are tested against the model of the scanner only
(`tests/driver/test_experiments.py`); the two tools were tried on made-up data with
a known noise, a known full pixel and a pass moved by one line. (Both ran later
that day: ["The sweep on the scanner"](#the-sweep-on-the-scanner-2026-12-07), ["The frame test on the
scanner"](#the-frame-test-on-the-scanner-2026-12-07-1915).)

## The sweep with the slot empty (2026-12-11)

`optiscan start` with no holder (no move), then `optiscan sweep --no-holder`:
no load; in its place the load's last writes (`36 = fc`, `3a = 00`,
`36 = fc`, `33 = 0e`, no motor), then the sweep as always, the reads of
0x101, 0x31 and 0x32 taking the empty slot's holder bits (no loader bit in
0x101, 0x31 ff, 0x32 bit 2 clear). It ran to its end, 24 blocks, and left
0x01 = 02, 0x02 = 00, 0x03 = 20, 0x31 = ff, 0x32 = 9d, 0x33 = 2e,
0x100 = f0, 0x101 = d8. Blocks in `local/captures/sweep-20261211-noholder`.
Against the sweep with the holder loaded an hour before, same lamp
(`sweep-20261211-matte`): open light at gain code 0 and the vendor's period
1.005, 0.997, 0.986 of it (red, green, blue), pixel by pixel 0.98 to 1.01;
noise and S/N the same. So the light the calibration sees does not depend on
the holder: the sensor and lamp can be measured without one. **[hw]**

`optiscan calibrate --no-holder` after a new `start` with the slot empty ran
to its end as well (2026-12-11 14:34, `local/captures/calibrate-20261211-143446-noholder`),
left 0x01 = 02, 0x02 = 00, 0x31 = ff, 0x32 = 9d, 0x33 = 0e, 0x100 = f0,
0x03 = 20, 0x101 = d8: offsets +3, -1, 0, white 33184, 45271, 51948, gain
codes 44, 33, 27 (the trace of 2026-12-06: 47, 37, 43). Whole white line
27858, 37925, 40358 against 28843, 38287, 32373 in `calibrate-20261207-112252`:
0.966, 0.991, 1.247 with the lamp changed by hand. **[hw]**

(The lamp of these sweeps was changed by hand on 2026-12-11: lamp-board trimmer
R4 turned to its end, white current 25.4 to 31.9 mA, and five blue 3 mm LEDs
on the empty IR footprints D1, D3, D5, D7, D9; the log is in
`local/photos/2026-12-11/lamp-measurements.md`. The blue LEDs were taken off
again the same day: their bodies took about a fifth of the white light and
made the line uneven. With R4 alone, `sweep --no-holder`
(`local/captures/sweep-20261211-noblue`) reads open light at gain code 0 and
the vendor's period 35819, 48048, 41449, 1.231, 1.233, 1.260 times 2026-12-07,
max/min along the line 1.27, 1.25, 1.25 as with the factory setting. **[hw]**)

## The sweep on the scanner (2026-12-07)

`optiscan sweep --gains 0,0,0 --gains 27,12,22 --gains 50,50,50` after `start`
and `load`, empty holder; first run of this sequence on the scanner. It ran
to its end, 36 blocks, and left 0x01 = 02, 0x02 = 00, 0x03 = 20, 0x09 = 00,
0x31 = f7, 0x32 = 9d, 0x33 = 0e, 0x100 = f0, 0x101 = d8. Blocks in
`local/captures/sweep-20261207-182120`, read with `tools/trials/sweep.py`. **[hw]**

Gain codes 0, 0, 0 (offsets 41, 41, 43), red, green, blue:

| Period | Took, s | Level | Per unit | Noise lit | Noise dark | S/N | Cut % |
|---|---|---|---|---|---|---|---|
| 100 % | 0.78 | 29090, 38964, 32906 | 1.00, 1.00, 1.00 | 285.5, 323.0, 302.8 | 28.2, 29.9, 29.8 | 102, 121, 109 | 0, 0, 0 |
| 125 % | 0.96 | 36622, 48706, 41407 | 1.01, 1.00, 1.01 | 316.0, 345.6, 331.9 | 28.2, 29.9, 29.7 | 116, 141, 125 | 0, 0, 0 |
| 150 % | 1.13 | 44076, 57667, 49683 | 1.01, 0.99, 1.01 | 339.4, 316.7, 348.7 | 28.2, 29.9, 29.8 | 130, 182, 142 | 0, 0, 0 |
| 175 % | 1.32 | 51297, 63800, 57449 | 1.01, 0.94, 1.00 | 348.5, 60.9, 333.8 | 28.3, 29.9, 29.8 | 147, -, 172 | 0, 52.1, 0 |
| 200 % | 1.49 | 58037, 64862, 63528 | 1.00, 0.83, 0.97 | 317.7, 0.0, 166.3 | 28.2, 29.9, 29.8 | 183, -, - | 0, 96.7, 48.7 |
| 250 % | 1.86 | 64777, 64880, 64854 | 0.89, 0.67, 0.79 | 0, 0, 0 | 28.3, 29.9, 29.8 | - | 89.5, 100, 100 |

Gain codes 27, 12, 22 (offsets 27, 34, 30): 45282, 46318, 46468 at 100 %
(1.557, 1.189, 1.412 times the levels at code 0), noise lit 443.0, 385.1,
427.2, dark 43.9, 35.4, 42.0, S/N 102, 120, 109; at 125 % S/N 116, 141, 125;
cut off from 150 % on. Gain codes 50, 50, 50 (offsets 12, 13, 15): every lit
block cut off at 65055 to 65265, dark noise 82.9, 87.2, 87.7.

What it says:

- `LPERIOD` sets the line period with motor power off. A block of 128 lines
  takes 0.72 s x period / 100 plus 0.06 s at every period and every gain,
  and the level per unit of period stays at 1.00 to 1.01.
- The gain code does not change the ratio of signal to noise: the same S/N
  at the same period with codes 0, 0, 0 and 27, 12, 22.
- The converter adds no noise of its own that can be seen. Dark noise over
  gain: 28.2, 29.9, 29.8 at gain 1; 28.1, 29.7, 29.8 at 1.56, 1.19, 1.41;
  27.6, 29.1, 29.2 at 3.0. A weak channel gains nothing from a higher code.
- The dark noise does not rise with the line period from 100 to 250 %.
- The mean level is linear up to the converter's end (cut-off at 64800 to
  64900 at code 0, 65055 to 65265 at code 50). The noise of the lit lines
  stops following the square root above about 50000 counts with nothing
  counted as cut off: red 348 at 51297 and 318 at 58037 where 379 and 403
  would follow from the block at 100 %, green 317 at 57667 for 393. Read as
  a pixel running full near 50000 counts at unit gain, a little below the
  converter's end. Not ruled out: part of the line cut off below what the
  tool counts.
- Open light at code 0 and the vendor's period is 0.44, 0.59, 0.50 of the
  range, a little below the 0.48, 0.63, 0.53 worked out above. With a
  ceiling of 50000 counts and the same shares of a colour negative (0.48,
  0.22, 0.12) the film base reaches it at about 3.6, 5.8 and 12.6 times the
  vendor's exposure. Worked out, not measured on film.
- The gain codes are 1.557, 1.189, 1.412 for 27, 12, 22, as computed.

So the range there is comes at unit gain, the noise is bought with exposure
alone, and the longest exposure of a channel is set by about 50000 counts at
code 0. `frametest` need not be repeated with other `--gains`.

## Scanner noise against film grain from two repeated passes (2026-12-07)

Data: passes 2 and 4 of `local/scans/20261207-211026-backtest` (both
backward, exposure 2, same 1600 lines, shift between them 0 lines and 0
pixels). Lines 200-1480, centre 2048 pixels, blocks of 32x32. Per block and
channel: noise in one pass = std of the pixel-to-pixel difference across /
sqrt 2; scanner noise = std of the pixel-to-pixel difference of (pass 2 -
pass 4) / 2 (grain and picture are the same in both and cancel); film part =
root of the difference of the squares. Medians over blocks by quartile of
level. Computed by a one-off script, not a tool in the repo.

| channel | level | noise in one pass | scanner | film part | scanner share of variance | level / scanner noise |
|---|---|---|---|---|---|---|
| red | 17137 | 382.7 | 288.2 | 251.9 | 57 % | 59 |
| red | 27640 | 684.1 | 371.4 | 574.4 | 29 % | 74 |
| red | 37230 | 718.1 | 437.0 | 569.8 | 37 % | 85 |
| red | 46438 | 728.8 | 510.2 | 520.4 | 49 % | 91 |
| green | 8798 | 321.5 | 191.5 | 258.2 | 36 % | 46 |
| green | 14097 | 462.1 | 237.2 | 396.5 | 26 % | 59 |
| green | 17904 | 427.0 | 265.8 | 334.2 | 39 % | 67 |
| green | 20668 | 468.6 | 312.3 | 349.3 | 44 % | 66 |
| blue | 4844 | 211.2 | 152.8 | 145.8 | 52 % | 32 |
| blue | 8700 | 272.2 | 195.3 | 189.6 | 51 % | 45 |
| blue | 10613 | 247.4 | 214.6 | 123.1 | 75 % | 49 |
| blue | 11674 | 282.7 | 230.7 | 163.5 | 67 % | 51 |

- The plain std of the pass difference (not pixel-differenced) is 5-25 %
  higher (red 322.5 at 17137, blue 177.8 at 4844): some of the difference
  between passes is not white.
- Scanner noise is uncorrelated between channels: correlation of the pass
  difference red-green -0.001, green-blue 0.001, red-blue 0.003. Film detail
  (pixel difference of the mean of the two passes) correlates between
  channels 0.59 (red-green at a line offset of -12, blue-green at +12, the
  known offsets between the channel rows). So the colour speckle of a scan is
  scanner noise; grain is mostly common to the channels.
- Scanner noise grows about as the root of the level (red 288 at 17137 to 510
  at 46438: x1.77 for a level x2.71, root 1.65): it is noise of the light, in
  agreement with the sweep (the converter adds none). Blue is worst: least
  light through the orange mask.
- Agreement with the join: scanner part divided by root 3 (exposure 6 against
  2), film part kept, predicts x0.81 blue, x0.79 red, x0.87 green in dense
  film; the join measured x0.82, x0.83, x0.95.
- Consequence: only more light per channel lowers the colour noise: longer
  exposure for green and blue (red clips at exposure 6, green at 12, blue
  nowhere in the frame test), i.e. exposure per colour in the pass or a join
  with a longer second exposure.
- Limits: one pair of passes, one stretch of one frame; "film part" also
  holds fine picture texture.

## The frame test on the scanner (2026-12-07 19:15)

`optiscan frametest` with the defaults after `start` and `load`, a colour
negative in the holder; `local/scans/20261207-191509-frametest`, read with
`tools/trials/frametest.py`. The first run of the frame-by-frame sequence on the
scanner. **[hw]**

- The sequence ran to its end and the quit move followed (0.918 s, vendor
  0.92). Every move to the lines took 1.6 s, the holder was back 2.4 to
  3.2 s after the last data. The passes of 1600 lines took 17.9, 35.9, 53.8
  and 107.6 s at exposures 2, 4, 6 and 12. After the passes: 0x02 = 30,
  0x03 = 20, 0x101 = f8; after the quit: 0x01 = 22, 0x02 = 18, 0x31 = 77,
  0x32 = 9f, 0x33 = 8e, 0x101 = f8.
- Dark lines at the line period of each exposure, against exposure 1 (red,
  green, blue): +2.2, +2.2, +1.8 counts at 2; +6.0, +6.2, +4.9 at 4; +9.9,
  +9.9, +8.0 at 6; +21.5, +21.3, +17.1 at 12. Their scans took 1.50, 2.96,
  4.42 and 8.82 s, 3 to 5 % over the time the line period alone gives.
- Gain codes 0, 0, 0, offsets 40, 42, 41, white lines 28802, 38357, 32357.
  Levels of the first pass: thin places 45417, 20106, 11405, dense 17761,
  9107, 4973.

| exposure | cut off, % (r g b) | level against pass 1 (r g b) | shift of the pair, lines | alike moved / unmoved | noise of the dense places, % (r g b) |
|---|---|---|---|---|---|
| 2 | 0, 0, 0 | 1.000, 0.999, 1.001 (pass 2) | 3 | 0.916 / 0.887 | 3.79, 6.39, 7.45 |
| 4 | 0, 0, 0 | 1.02, 1.03, 1.02 | 1 | 0.997 / 0.996 | 1.39, 1.99, 2.56 |
| 6 | 3.2, 0, 0 | 0.96, 1.04, 1.04 | -1 | 0.998 / 0.993 | 1.02, 1.39, 1.91 |
| 12 | 20.5, 10.1, 0 | 0.60, 0.87, 1.07 | 3 | 0.995 / 0.945 | cut, 1.37, 1.77 |

What it says:

- Red is cut at exposure 6 already, green at 12, blue nowhere. The sweep had
  them reach the ceiling at about 3.6, 5.8 and 12.6; on this film it is
  between 4 and 6, between 6 and 12, and past 12.
- From 4 to 6 the noise falls about as the square root of the light. From 6
  to 12 blue falls from 1.91 to 1.77 where the light alone would give 1.35,
  and green does not fall: past about 6 the grain of the film is what is
  seen. The tool names 4 for red and 6 for green and blue as the shortest
  exposure within 10 % of the lowest noise.
- The pair at exposure 2 is not to be trusted: its passes are 3 lines apart
  and alike only to 0.916 where the other pairs have 0.995 to 0.998, so its
  noise is likely raised by the two passes not matching, and the fall from 2
  to 4 by more than the square root is not a finding.
- Two passes over the same lines are 3, 1, -1 and 3 lines apart along and 0
  pixels across. Joining passes needs the shift along found for every pair;
  the move does not repeat to the line.
- The level rises with the exposure by more than the exposure: +2 % at 4,
  +4 % at 6 (green, blue), +7 % for blue at 12. The lamp warming over the 7
  minutes and a sensor not linear on film would both do it; the trial does
  not tell them apart. (The next section: it is not the pixels running full.)

### Where the sensor stops being linear, from the frame test (read 2026-12-07)

`python3 tools/trials/response.py local/scans/20261207-191509-frametest`: the passes
at 4, 6 and 12 against the two at 2, by the counts above the dark level the
sensor had collected in the longer pass (value x exposure x white line /
table level; gain codes 0, 0, 0). Medians over means of 8 x 8 pixels. Columns
in thousands of counts, from:

| | 8 | 12 | 16 | 20 | 24 | 28 | 32 | 36 | 40 | 44 | 48 | 52 | 56 | 60 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| red at 4 | | 1.022 | 1.025 | 1.027 | 1.027 | 1.027 | 1.027 | 1.026 | 1.021 | 1.018 | 1.011 | 1.005 | | |
| red at 6 | | | | | 1.042 | 1.043 | 1.040 | 1.038 | 1.036 | 1.032 | 1.025 | 1.018 | 1.002 | 0.967 |
| green at 4 | 1.018 | 1.021 | 1.025 | 1.028 | 1.030 | 1.030 | | | | | | | | |
| green at 6 | | 1.030 | 1.037 | 1.039 | 1.041 | 1.042 | 1.042 | 1.041 | 1.037 | 1.032 | | | | |
| green at 12 | | | | | | | 1.064 | 1.064 | 1.061 | 1.053 | 1.045 | 1.035 | 1.019 | 0.979 |
| blue at 4 | 1.021 | 1.027 | | | | | | | | | | | | |
| blue at 6 | 1.032 | 1.038 | 1.045 | 1.048 | | | | | | | | | | |
| blue at 12 | | 1.060 | 1.063 | 1.065 | 1.070 | 1.074 | 1.075 | 1.075 | 1.072 | | | | | |

(Red at 12 is cut off over a fifth of the lines and left out.)

What it says:

- The ratio is level, within 0.3 %, from about 20000 up to 36000 to 40000
  counts, in every channel and at every exposure. Above that it falls: 0.5 %
  down at 40000 to 44000, 1 to 1.5 % at 44000 to 48000, 2 to 3 % at 52000,
  4 % and more from 56000, where single pixels are cut off. So a pixel is
  linear up to about 40000 counts above the dark level at unit gain, 0.8 of
  the 50000 the sweep found it full at and 0.6 of the converter's range, and
  bends over smoothly from there. The mean of open light in the sweep stayed
  linear to the converter's end; why the two differ is not known (means of
  8 x 8 pixels of film against means of whole lines of open light).
- The noise of the pairs says the same: in counts it rises with the level up
  to 40000 to 48000 and falls above (red at 4: 501 at 40000 to 44000, 405 at
  48000 to 52000).
- This is why the join had to stay below half of the clip level (["`scan
  --plan --ultra`"](there-and-back.md#scan---plan---ultra-two-forward-passes-per-frame-written-2026-12-07-run-once-that-day-see-below)), and what "a channel reads low well before it
  clips" is.
- The rise of the level with the exposure (+2.7, +4.2, +7.5 % at 4, 6, 12)
  is there at every level, so it is not the pixels running full. It is a
  little smaller at the low end (green at 4: 1.018 at 8000 counts, 1.030 at
  24000), as a black level off by some tens of counts in one of the passes
  would make it. The cause is not found.

The longest exposure that keeps the film base of a channel within 40000
counts, with the base at 0.476, 0.212, 0.115 of open light (13800, 8200, 3750
counts per unit of exposure): 2.9 for red, 4.9 for green, 10.7 for blue. Of
the exposures there are: 3 for red (the base at about 41000, at the very edge:
the clearest film reads no more than 0.5 % low), 4 for green, 8 for blue (at
12 the base is at about 45000, 1 % low). Worked out from the one trial; a pass
of the whole frame has not been read this way.

What follows for several passes of a frame:

- The ordinary pass at 3 is where red allows; 4 would put the red base at
  55000.
- A second pass has a physical reason only for a channel short of light. The
  mask of the film leaves blue 3.7 times and green 1.7 times less light than
  red, the exposure of a pass is one for all channels, and red sets it. A
  second forward pass at blue's exposure fills blue; red gets nothing from
  it. Two equal passes can give at most x0.71 of the scanner's noise and gave
  x0.82 to x0.94 in luminance (["Ultra on the scanner"](there-and-back.md#ultra-on-the-scanner-3--12-and-twice-3-2026-12-07-each-run-once)), the rest being
  grain, which both passes share. No pass adds sharpness or range.
- By this curve the long pass of the pair would better be at 8 than at 12:
  blue still linear, green usable over more of the frame, a third less time.
  Not run on the scanner.

## Joining a short and a long exposure (written 2026-12-07)

Since 2026-12-27 the passes are placed by `optiscan/picture/place.py` first (pull request 45, by sipkewoudstra), and by the blocks described
here only when it finds too little to go by. Tiles of 256 x 256 over the whole width, a row every 64 lines, give for each row the
shift along, the tilt, the shift across and the width; the pass is resampled with Lanczos 3. Measured with an estimator of its own,
what is left of the shift along in rms lines, middle of the frame / its last 328 lines:

| passes | blocks | as sent (a row every 128 lines, none in the last 200) | a row every 64 lines, to the end |
|---|---|---|---|
| 135i, frame 3, forward against backward | 1.40 / 1.35 | 0.49 / 2.80 | 0.28 / 0.28 |
| 135, two scans of one strip, frame 1 | 1.19 / 0.33 | 0.58 / 3.06 | 0.36 / 0.25 |
| frame 2 | 1.01 / 0.53 | 0.60 / 1.89 | 0.37 / 0.29 |
| frame 3 | 1.19 / 1.02 | 0.67 / 1.07 | 0.39 / 0.39 |
| frame 4 | 1.50 / 0.50 | 0.71 / 0.85 | 0.44 / 0.34 |
| frame 5 | 1.28 / 1.43 | 0.76 / 2.46 | 0.48 / 0.19 |
| frame 6 | 1.41 / 1.64 | 0.73 / 2.84 | 0.40 / 1.43 |

The shift swings by a line or two within some 400 lines and goes on doing so to the last line. No scan has been made with it yet.
Two strips are left where it is about as far off as the blocks, both to be looked at again with the single passes of one scan of a 135:

- The last 100 lines or so of a pass that ends with the film: past the middle of the last row of tiles the shift is held. On the 135
  rows above, cut where the film ends, 0.4 to 1.7 lines rms over the last 230 lines (blocks 0.5 to 4.0); the table has 17 to 98 lines of bar
  behind the film there. A last row of tiles of 128 x 128 brought it to 0.4 to 0.9.
- The start when the first pass of the frame ran backwards: the picture then begins before the first row (`SKIP`). On the 135i pair
  with the roles changed 1.15 lines rms over some 180 lines (blocks 1.39); with `SKIP` 128 it was 0.35. Two scans of a strip cannot judge that,
  their bar lies some 70 lines elsewhere against the film, and there it pulled the start off by 8 to 49 lines.

Neither way compares the placed pass with the reference: a pass whose motor slips by more than some 120 lines would be averaged in
off its place, as before. A check by cells of 32 x 32 was tried and left out: on a 135 it threw away 64-line bands that lay right, as
one or two cells decided for the whole width. scan.json says of each pass whether it was placed "fine", by the "blocks", or "dropped".
The rest of this section is of 2026-12-07.

`python3 -m optiscan.picture.merge <backtest dir> [--out DIR] [--short N --long N]`
joins two stored passes of one stretch, one with a short and one with a long
line exposure, into `merged.raw` (format of `frame-1.raw`, on the short pass's
lines) and `merged.json`. Nothing here talks to the scanner. Method: the
backward pass is turned round; a shift map from green in blocks of 200 lines
(the search of `tools/trials/backtest.py`, the line shift refined by a parabola
through the correlation, bad blocks filled from good neighbours, median of
three, linear in between; the pixel shift rounded); the long pass resampled
onto the short one's lines; per channel long = a * short + b fitted on 8 x 8
block means (the scale is measured, not assumed); weight of the long pass 1
below 0.85 and 0 above 0.95 of the level at which the long pass clips, by the
largest long value within 2 lines and 2 pixels; merged = w * (long - b) / a +
(1 - w) * short. **Checked only on one pair of passes**
(`local/scans/20261207-212350-backtest`, 5500 lines, exposures 2 and 6; 8 s)
and, for the alignment only, on the equal-exposure pair 1 and 2 of
`20261207-213349-backtest` with `--force` (a 0.9992-1.0017, b +1, as it
should be).

Numbers of the real run:

- Shift: 26 of 27 blocks match (the first block, corr 0.11, does not); lines
  -92.9 to -82.5, pixels -2 to 0; 89 lines of the short pass have no long data.
- The levels of the two passes are about the same, not 3 times apart: a
  1.035 (red), 1.039 (green), 1.045 (blue), b -17, -9, -13 counts, spread of
  the block means 10, 7, 9 counts. (The calibration is made at each exposure,
  so the exposure number does not scale the raw values.)
- **The design assumed the long pass clips near full scale; it does not.** At
  exposure 6 the red of the long pass piles up at about 33500-34000 (a
  plateau of most pixels, median 33135, maximum 37568) while the short red
  goes up to 52435; green (maximum 23763) and blue (13697) of the long pass do
  not clip. The tool therefore finds the clip level per channel from the
  blocks (red 36212 by its measure) and puts the weights against that.
- Shares taken from long / mixed / short: red 59.9 / 9.7 / 30.5 %, green and
  blue 99.9 / 0 / 0.1 % (the 0.1 % are the lines without long data).
- Long (in the short scale) minus short where both are unclipped, by quartile
  of the short level: medians within +-30 counts (red +-40) in every band,
  spread (one pixel, noise of both passes) 30-45 counts in the darkest bands
  and 110-600 in the brighter ones.
- Noise (pixel-to-pixel difference over sqrt 2, in the darkest tenth of the
  blocks where the long pass is used, 32 x 32 pixels): short against merged
  red 353 -> 293 (x0.83, at level 13330), green 354 -> 338 (x0.95, level
  8642), blue 202 -> 167 (x0.82, level 4678). Less than the root of the light
  (x0.58); the equal-exposure pair gives x0.88-0.92 by the same measure, so
  part of that figure is the grain of the film, which both passes see, not
  noise.
  The measured split between scanner noise and film grain is in
  ["Scanner noise against film grain from two repeated passes"](#scanner-noise-against-film-grain-from-two-repeated-passes-2026-12-07) above.
