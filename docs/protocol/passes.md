# Kinds of pass: preview, resolutions, frame by frame

What passes there are besides the whole strip at 3600 dpi: the 300 dpi preview, the other resolutions, one frame at a time, several frames in one go.

Part of the [protocol notes](../protocol.md); the marks in square brackets that say where a statement comes from
are explained there.

## Other resolutions in the vendor driver (read 2026-12-07; 300 dpi run once that day by `prescan`)

From `CScan::SetScanParam`, `StartScan1`, `SetScanBuf`, `StartMove`,
`CAsic::SetSTEPNO`, `SetBUFSEL`, `LinePixels`. **[mac]**, **[cfg]**. No
recording has a pass at anything but 3600 dpi. The pass at 300 dpi and
exposure 1 ran on the scanner once (`prescan`, see ["Prescan and the scan frame
by frame on the scanner"](#prescan-and-the-scan-frame-by-frame-on-the-scanner-2026-12-07-2023)); 600 to 1800 dpi have not been sent.

- The config has two register sets per film type and colour mode, `300` and
  `3600`, and both include the same block (`Speed2`): the driver takes the
  smallest key that is not below the resolution asked. So every resolution
  runs with the registers of the recorded pass; `MinDpi` is 300,
  `TPAPreviewDPI` 600.
- Across and along are separate. Along the holder any resolution goes: it
  only sets the speed of the holder. `SetSTEPNO` gets the resolution along and
  cuts the scan table off at `LPERIOD * ydpi / (MotorDPI << step select)`
  ticks: 583 at 300 dpi (24 half steps a line, 4288 half steps/s; fast moves
  run at 4800), 7000 at 3600. STEPNO and FASTNO (regs 0xa4/0xa5, 0xaa/0xab)
  are the steps up to the first of that period: 140 at 300 dpi, 41 at 600, 21
  at 900, 13 at 1200, 7 at 1800, 3 at 3600 as recorded. `SetBUFSEL` (reg 0x2b)
  follows as for a longer exposure: 0x39 at 300 dpi with whole lines.
- Lines (LINCNT, regs 0x25-0x27; `SetScanBuf`): the area (`AreaPage`, 72000
  units of 1/7200 inch) at the resolution along, plus twice `LineSpace` at that
  resolution and one, plus `DiscardLine` = 54 thousandths of an inch:
  36000 + 25 + 194 = 36219 at 3600 dpi, as recorded; 3019 at 300.
- `StartMove` would first move the holder back by the way the ramp takes and
  by `DiscardLine`; with the holder at its start that distance is negative,
  `MoveCarriage` refuses, and the driver only writes the fast table again:
  that is why the recorded pass has both tables and no move before it. At a
  lower resolution the ramp is longer (140 steps in 0.08 s at 300 dpi), so the
  picture comes about 8 lines of 300 dpi late (0.7 mm); worked out from the
  table, not measured.
- Across, the sensor gives 7200 / `SensorSpeed` (2) = 3600 dpi, and the driver
  takes the largest of the divisors 1, 2, 3, 4, 5, 6, 8, 10, 12, 15 that still
  gives the resolution asked. The pixel window (STRPIXEL, ENDPIXEL) stays in
  sensor pixels; DPISET (regs 0x2c/0x2d) = resolution across x 1200 / 3600:
  1200 at 3600 dpi as recorded, 100 at 300. A line is then
  (ENDPIXEL - STRPIXEL) x DPISET / 1200 pixels. How the shading table and the
  calibration scans go with a smaller DPISET has not been read.

`scan --dpi N` (300, 600, 900, 1200, 1800; `optiscan/plustek/sequences/scan.py`) uses the part
along the holder only: scan table, STEPNO/FASTNO, reg 0x2b and LINCNT by the
arithmetic above, half steps as the vendor has them, everything else the
recorded pass. A line keeps its 5184 pixels, so calibration, shading table and
line format are the proven ones; `optiscan/film/frames.py` and `tools/passes/positive.py`
average 3600 / N pixels across to make the pixels square (which also takes the
noise down). The three sensor rows lie N / 300 lines apart. With the line
period unchanged a pass takes N / 3600 of the time: 17 s at 300 dpi and
exposure 1, 34 s at the default exposure. On the scanner: 300 dpi at exposure 1
once (17.0 s, by `prescan`); the other resolutions and 300 dpi at the default
exposure not yet.

## Prescan and a second scan (written 2026-12-07, each run once that day)

`optiscan/film/meter.py`, `python -m optiscan prescan | meter`. `prescan` and a second
scan after it (`scan --after-pass --plan`) ran on the scanner once, see ["Prescan
and the scan frame by frame on the scanner"](#prescan-and-the-scan-frame-by-frame-on-the-scanner-2026-12-07-2023).

What a pass can be given, from what is known so far:

- one exposure for the three colours (the line period; one lamp). The chip
  can expose each colour for its own time, but the vendor does not switch
  that on here, and whether the sensor has it is not known (it has, by the
  trial of the same day: ["Exposure per colour"](exposure.md#exposure-per-colour-read-2026-12-07-tried-once-that-day));
- gain codes, which do not change the noise: the dark noise grows with the
  gain (44, 35, 41 counts at codes 27, 12, 22; 73, 58, 70 at 47, 37, 43: 1.66
  times, the gains differ by 1.70). They only decide where the converter runs
  out;
- the level of the shading table, which is arithmetic in the chip.

So a prescan can settle one number, the exposure. `prescan` is `scan --dpi 300
--exposure 1 --keep` with the default levels, then the measure: per window and
colour the 99.9th percentile (the thinnest place), the median and the 0.1th
(the densest), 4 % of the window left out at each end and every sixth pixel
taken. A sample is the share of the open light times the level of the table,
so at exposure N the converter sees sample / level x N x the level of the gain
codes (3/4 of full scale up to 2, half above); the longest N that keeps the
thinnest place below 0.9 of full scale is named.

On the stored passes of 2026-12-07 (3600 dpi, same strip): thinnest place
47600 to 50500, 21600 to 22800, 12600 to 13100 in the six windows, so 0.70 to
0.74 of the converter's range in red at exposure 2 and 3, 0.93 to 0.99 at 4,
with green at 0.33 and blue at 0.19 of what red takes: the strip takes 3, and
every frame the same, because the thinnest place of each window is the clear
film at the edge of the frame, not the picture. On this film red decides and
blue gets a quarter of the light red gets; only a bluer light would change
that. Where the sensor itself runs out is not known: it is linear at 2.

A second scan without a new load: the state a pass leaves differs from the one
the load leaves in reg 0x02 (30 for 1c), reg 0x03 (20 for 00 or 30) and the
feed-finished bit of reg 0x101 (f8 for d8). The scan set-up writes 0x02 and
0x03 first. `scan --after-pass` and `prescan --after-pass` send the transfers
of a first scan from that state and accept reg 0x101 with the feed-finished
bit set or clear wherever a first scan reads it clear (which transfer clears
it is not known; the load's back move ends with it clear, the pass's return
with it set). The calibration that comes first runs with motor power off.

The vendor driver calibrates before every scan, a second one too **[mac]**:
`CScan::Calibration` has a short cut ("direct scan": lamp type 1, same source,
resolution, width and depth as the scan before) that would leave the
calibration out, but in this build the flag is cleared right before it is
looked at, so the whole calibration always runs. So a second scan of the
vendor's would send what `--after-pass` sends; no recording shows one.
`prescan --after-pass` and `scan --after-pass` without `--plan` have not been
run. (The second has since, 2026-12-08: ["The modes against each other"](pictures.md#the-modes-against-each-other-and-against-the-vendor-program-2026-12-08).)

## Frame by frame (written 2026-12-07, run that day by `frametest` and once by `scan --plan`)

`optiscan/plustek/sequences/framescan.py`, `scan --plan`; `optiscan/film/preview.py`. `scan --plan` ran on
the scanner once, six frames at exposure 3 (see ["Prescan and the scan frame by
frame on the scanner"](#prescan-and-the-scan-frame-by-frame-on-the-scanner-2026-12-07-2023)); `tests/driver/test_framescan.py` runs it against a model of
the scanner. The sequence under it (one calibration, then per pass a
move to the lines, the pass and the holder's return) ran on the scanner once,
eight passes over the same lines, see ["The frame test on the scanner"](exposure.md#the-frame-test-on-the-scanner-2026-12-07-1915).

What the prescan gives, tried on a stand-in made from the stored pass of
2026-12-07 13:25 (every twelfth line, averaged): `preview.png` (the six frames
turned positive roughly, 2582 x 290, in 2 s), `prescan.json` with the levels
and the plan, and the table on the terminal.

What the numbers of that strip say about an exposure for each frame:

- The thinnest place of every picture is clear film, as thin as the gaps
  between the frames: the deep shadows of the scenes. 10 to 14 % of frames 1,
  3 and 4 and about 1 % of frames 2, 5 and 6 lie within 10 % of the film base.
  So the longest exposure that cuts nothing off is the same for every frame,
  3 (red at 0.70 to 0.74 of the converter's range with the gain codes at half
  scale; 0.93 to 0.99 at 4), and it is the film base that sets it, not the
  frame.
- A frame gains from a longer exposure only where it is dense, and only if
  its thin places are let go or taken from a second, shorter pass of the same
  frame. At exposure 6 the share of the picture past the converter's range
  would be 52, 13, 32, 52, 7, 13 % in the six frames, at 8 it is 70, 33, 54,
  66, 18, 49 %. Putting two passes of a frame together is not written.
- The meter leaves out lines that are clear film from side to side (a gap
  between two frames inside the window); on this strip it found none.

The sequence: scan set-up and the whole calibration once, gain codes aiming at
half of full scale; then per frame the shading table again if the exposure
changed (its level divided by the exposure), lamp on, a fast move, the pass,
the chip's own return.

- The move is the forward move of the holder load with the fast table of a
  scan (the quit move's): `02 = 18`, `ae = 00`, `af = ff`, FEEDL, the table to
  both addresses, `0f = 01`. FEEDL = first line x 2 - 510: `CAsic::MoveCarriage`
  counts 1/7200 inch, which is a half step, and takes the 255 ramp steps of
  each end off (one inch gives the recorded 6690). `CScan::StartMove` moves the
  holder so before a scan that does not begin at the start **[mac]**; no
  recording has it. A frame's pass begins 200 lines before its window and ends
  200 after it, plus the 24 lines of the colour rows.
- The pass is the pass of `scan` in quarter steps with LINCNT of the frame.
- Not known: what reg 0x101 reads away from the home sensor with a scan set
  up (the load's forward move ends with f0, lamp off; the run expects f4 and
  then accepts the feed-finished bit either way), what reg 0x100 reads there
  (not compared), and whether the chip's return (AGOHOME) from the middle of
  the holder ends at the home sensor as it does from the far end. If reg 0x101
  is not f8 after the return, the run ends with the motor stopped and says
  whether the holder is at the sensor.
- Exposures 6 and 8 are there for dense frames (line period 84000 and 112000
  ticks, a quarter step every 8.4 and 11.2 ms): by the arithmetic of 2 to 4;
  run only by `frametest` (6, with gain codes 0, 0, 0), 8 never.

## A preview frame by frame

Written 2026-12-10, not the vendor's; run once on the scanner (below). `FramePasses(..., dpi=300)` makes every pass of a
scan frame by frame the quick pass of a preview (half steps, the line count and the motor table of `scan --dpi 300`)
over one frame, with the frame's exposure; the fast move before it, the chip's return after it, the one calibration
and the dark lines per exposure are those of the scan frame by frame at 3600 dpi. The editor's Preview uses it once a
first preview has found the frames: each ticked frame at the exposure of its row, with the OptiScan passes where
ticked, joined as in a scan.

`framescan.preview_start` places a pass so that its first line is a given line of the first preview: a pass loses
`scan.ramp_lag` lines to its ramp (8.3 at 300 dpi and exposure 1, 1.15 at 3.3, 0.15 at 12; 1.8 at 3600 dpi), so the
move of a longer exposure ends up to 98 lines of 3600 dpi earlier. Arithmetic only: where the lines really fall is
to be read from the first run. Each pass takes 32 lines of the preview around the frame's window (16 in the first run).

What the run on the scanner has to show: that a pass at 300 dpi starts after a fast move from the middle of the
holder, that the chip returns the holder from there, that 300 dpi works at an exposure above 1, and whether the
frames lie on the lines of the first preview.

Run once on the scanner, 2026-12-10 09:17, from the editor (`local/scans/20261210-091754` on the preview
`20261210-091702`): frame 1 at 3.3, 5.5 and 12, 458 lines each, the passes 8.6, 14.2 and 30.9 s, each move 1.55 s,
the returns 4.1 to 4.8 s, `0x101 = f8` after it; 92 s in all. The pass starts after the move, the chip returns the
holder, 300 dpi works at these exposures. The picture of the pass at 3.3 lies 13 lines of 300 dpi later than the
first preview has it (correlation 0.98; the levels 1.03 to 1.04 of the first preview's, the shading table being
made for each exposure): `preview_start` is off by that much at 3.3, and its arithmetic is not corrected, one
exposure being all that is known (the passes at 5.5 and 12 were not kept). Since then each pass takes 32 lines
around the window, the editor puts a frame where its picture matches the preview before it
(`app/scanning/scanner.py`, `late_lines`, 24 lines either way) and writes the lines found to `scan.json` as `late_lines`,
which is where the lag at other exposures can be read. The three passes were not joined in that run: the join
(`optiscan/picture/merge.py`) looks for the shift in blocks of 200 lines after 100 skipped, and a pass of 458 lines has one
such block where three are asked. For passes at 300 dpi the editor now sets blocks of 64 lines, 24 skipped, a
search of 24 lines (`PREVIEW_JOIN`); on the stored pass of the simulation three passes join, on the scanner this
has not run.

A second run, 2026-12-10 09:33 (`local/scans/20261210-093347` on the preview `20261210-093306`), several frames:
the three passes of frame 1 (3.3, 5.5, 12; 490 lines each) came in, then the first pass of frame 2 (exposure 3.2 or
3.4) stopped with "pass: no data after 1 s" (`wait_data`, the vendor's limit for the first data). The move before
it had ended as every move (`0x101 = f4`). Five minutes later, before the scanner was switched off, `0x101` read
`c5`: motor bit set, buffer empty, neither "feed finished" nor "scan finished", the loader sensor clear; the stop
sent on the abort had not cleared the motor bit. The cause is not known. What this pass had that no pass run before
it had: a shorter exposure after a longer one in the same run (3.2 after 12), and a pass at 300 dpi over a frame
other than the first. The cold start after off and on brought the holder an inch outwards and not out of the
scanner (it had stopped at frame 2).

The three files of frame 1 were left on the disk. Against the first preview their pictures lie 12, 13 and 14 lines
late (3.3, 5.5, 12), the moves having gone 7.0, 7.7 and 8.0 lines short of 12 x row by the arithmetic of the ramp
lag: sent to 12 x row a pass would be 5.3, 5.6 and 6.3 lines late. `preview_start` now adds 4.9 + 0.115 x exposure
lines instead (`PREVIEW_LATE`); not run on the scanner.

A preview frame by frame is laid over the preview before it (the first one, or the last made frame by frame from
the same frames, `scan.json` names it as `of`): the frames left out stay as they were, and the cut has every frame
of the holder.

## Prescan and the scan frame by frame on the scanner (2026-12-07 20:23)

One load, a strip of colour negative in the holder (not the strip of the
passes before), then `prescan` and `scan --after-pass --plan` on its plan.
Both ran to the end at the first try. `local/scans/20261207-202305-prescan`,
`local/scans/20261207-202453`. **[hw]**

`prescan`:

- 3019 lines of 3019 in 17.0 s, the holder back 15.5 s after the last data;
  gain codes 27, 12, 21. After it 0x02 = 30, 0x03 = 20, 0x101 = f8 as after
  any pass (0x35 read fb for the 7b it had after the start; not followed up).
- The six frames were found. Their first lines are 304, 751, 1199, 1647, 2095,
  2542; the 3600 dpi pass of 18:29 has the windows at 3533, 8910, 14286,
  19655, 25022, 30384, a twelfth of which is 9 to 10 lines of 300 dpi less.
  `ramp_lag` gives 8.3 less 0.15. The film was another one, so the two are
  not the same edges; the frame passes below place the lag better.
- Film base 0.476, 0.213, 0.116 of open light; thinnest place of the six
  windows 46300 to 48700, 20800 to 21800, 11900 to 12500; exposure 3 for every
  frame, as on the strip before.

`scan --after-pass --plan` with exposures 3, 3, 3, 3, 3, 3:

- The second scan without a new load works: set-up, the whole calibration and
  the passes ran from the state the prescan left, every reply accepted.
- Gain codes 7, 0, 0 (aim: half of full scale). Dark lines at exposure 3:
  +5.1, +4.4, +3.6 counts against exposure 1; that scan took 2.23 s (2.15 if
  the line period held).
- Passes of 5537, 5537, 5537, 5525, 5513, 5513 lines, 92.6 to 93.1 s each;
  the move to the frame 1.6, 3.8, 6.0, 8.3, 10.5, 12.8 s; the holder back 4.1
  to 15.3 s after the last data. About 12 minutes in all. The chip's return
  from the middle of the holder ended at the home sensor each time (0x101 =
  f8 afterwards).
- Where the picture lies in its pass (lines whose green mean is above 1000):
  217 to 226 lines of holder bar before it and 203 to 219 after it, for the
  200 planned at each end plus the colour rows. So the prescan's lines turned
  into lines of 3600 dpi land within about 25 lines, two lines of 300 dpi,
  and the margin of 200 is enough.
- Levels: nothing at full scale in any colour; the clear film reads 48100 to
  50700, 21700 to 22800, 12300 to 12800 (99.9th percentile), the level of the
  prescan, as the table's level divided by the exposure should give. The
  pictures were not looked at.
- `quit` afterwards: move 0.915 s, the holder came out.

## Frames in one go forward (written 2026-12-10, run on the scanner that evening)

The editor's preview frame by frame and its scan of frames used to make, for
every pass, a fast move from the home sensor to the frame, the pass, and the
chip's return home. With six frames that is six trips there and back, and the
three passes of a frame with OptiScan three more each. The author asked for
fewer moves back and forth.

`framescan.chain_sweeps` (the editor uses it for both): frames next to each
other (their numbers follow) go in one run. One fast move to the first of
them; its pass without AGOHOME (`02 = 10`, "stay"); the next frame's pass
starts where that one stopped, with only `003=30` written first and the
shading table of its exposure ("here"); and so on; the last pass of the run
has AGOHOME and the chip brings the holder home. The passes of a run cover
the strip without a gap: each ends half way between its frame and the next.
A frame left out ends the run: the next run begins with a fast move, and the
frame left out is not scanned. The second exposures of OptiScan go the same
way after the first ones, over the same lines as each frame's first pass,
frames next to each other in one run; then the third.

What ran on the scanner of this: passes without AGOHOME stop at once after the
last line and a pass can start from there, forward after backward and the
other way (`backtest --sweeps`, 2026-12-07); a forward pass that started
where a backward one stopped lay on a pass after a fast move to 1-2 lines. A
forward pass that starts where a forward one stopped has not run; nor has a
run at 300 dpi in half steps. Where the picture of such a pass begins is
reckoned as after a fast move (the ramp lag of `preview_start` at 300 dpi,
none at 3600); the preview's join finds it by the picture anyway.

The preview frame by frame stopped four times on 2026-12-10 with "no data
after 1 s" on the first pass over frame 3, after the fast move there from the
home sensor (13:21 with no exposure 12 in the job, so not the pass after a long
one). The cause is in ["A shorter exposure after a longer one"](#a-shorter-exposure-after-a-longer-one) below.

On the scanner, 2026-12-10 evening, from the editor, the film of the day
(exposures 3.3, 3.4, 3.3, 3.2, 3.3, 3.4):

- 19:57 and 20:08, the preview of all six frames in one run, before the fix
  below: frames 1 and 2 came in (916 lines; frame 2's pass started where
  frame 1's stopped, so a forward pass from where a forward one stopped
  works), frame 3's pass gave no data. After it `0x101` read `f8` once and
  `c5` once (motor bit set, as at 09:33).
- 20:31, with the fix: all six frames in one run, 83 s, `0x101 = f8` after
  it (`~/Pictures/OptiScan/20261210-203141`, the editor's
  scans folder). Against the preview before, the frames lie 0, -1,
  -3, -4, -6, -8 lines of 300 dpi off the arithmetic (`late_lines`): each
  pass from where the one before stopped starts about 1.5 lines early, which
  the editor puts right by the picture.
- 20:33, frames 2 and 3 at 3600 in one run (3.4, then 3.3): 3 min 49 s, both
  frames whole with their margins, the joint between the passes in the strip
  between the frames, nothing missing or doubled there.
- 20:37, frame 5 alone at 3600: laid over the scan of frames 2 and 3 (they
  stay, `"kept"`), 2 min 14 s. The editor names the frames 2, 3, 5 in every
  tab and after Auto crop, and the export writes `frame-5.tif`.

## A shorter exposure after a longer one

Every pass that gave no data on 2026-12-10 had a shorter exposure than the
pass before it in the same run: 3.3 after 3.4 (twice, frame 3 of a run), 3.2
after 12 (09:33), and the four stops on frame 3 (3.3 after 3.4). Every pass
that ran had the same exposure as the one before or a longer one (09:17:
3.3, 5.5, 12; `frametest` 2, 2, 4, 4, 6, 6, 12, 12; the scans frame by frame
at 3 for every frame). The calibration writes the vendor's line period
(`LPERIOD`, exposure 1) back after each block of dark lines; the passes left
their own period in the chip, so the first pass of a run always came up to
its period from the shortest one, and a later pass could come down to it.
`FramePasses` now writes the vendor's line period back, motor stopped, before
every pass but the first (`framescan.py`, then `PAUSE_SETTLE`). With it the
run of 20:31 above went through three such steps down (3.4 to 3.3, 3.3 to
3.2, 3.4 to 3.3 at 3600 too). What in the chip needs it is not known: a line
counter that a shorter period comes in above is a guess.

2026-12-10 21:22, frames 2 and 3 at 3600 with OptiScan from the editor
(`~/Pictures/OptiScan/20261210-212223`): three runs of two passes, 3.4 and
3.3, then 5.7 and 5.5, then 12 and 11.9, each run from a fast move and home by
the chip; 22 min 35 s from the start of the calibration to the last line. All
six passes gave their lines: three steps down within a run and two steps up
from the run before. The editor joined the three passes of each frame; its
noise against the first pass alone, red, green, blue: frame 2 0.75, 0.76,
0.73; frame 3 0.84, 0.88, 0.93.

## The pass at 7200 lines per inch on the scanner (2026-12-07 19:46)

`scan --dpi 7200` after `load`, film in the holder, everything else at its
default, so exposure 2 and not the 1 of the arithmetic (["Sensor speed 1 on the scanner"](sensor-rows.md#sensor-speed-1-on-the-scanner-2026-12-07-1930)): a line every
11.2 ms. `local/scans/20261207-194603`. **[hw]**

- 72437 lines of 72437, the pass 811.2 s (72437 x 11.2 ms = 811.3), the
  holder back 15.5 s after the last data as after a pass at 3600. After:
  0x01 = 22, 0x02 = 30, 0x03 = 20, 0x32 = 9d, 0x33 = 0e, 0x101 = f8. The quit
  move followed, 0.915 s. Gain codes 27, 12, 21, offsets 27, 36, 31; dark
  lines at exposure 2 +3.7, +2.6, +2.5 counts, their scan 1.49 s.
- Six frames cut, 5074 to 5122 by 3486 to 3495 pixels after two lines are
  averaged to one; frame 1 is lines 7070 to 17315 of the pass.
- No detail beyond 3600 lines per inch (the film lay emulsion down, out of
  focus; emulsion up there is some, see the next section). Spectrum of frame 1 (lines 8000 to
  16191, pixels 1500 to 3999, Hann windows of 1024), amplitude in counts by
  band, along the holder: above 0.25 cycles a line, the limit of a pass at
  3600, it is level at 394, 235, 198 (red, green, blue), which is the floor
  of the pass at 3600 of the same film at the same exposure
  (`20261207-182902`: 396, 235, 197). The picture is down to within 6 % of
  that floor by 0.2 cycles a line (green 249 for 235), that is 0.4 cycles a
  pixel of 3600: the place where it was lost in the passes at 3600 (["Sharpness
  from a blade"](pictures.md#sharpness-from-a-blade-written-2026-12-07-run-once-that-day)). The frames themselves were not looked at.
- So along the holder the lens and the height of a pixel set the limit, not
  the motor's step. What the pass gives is two lines to a pixel: the light of
  twice the exposure in the same time as a pass at 3600 with twice the
  exposure.

## The pass at 7200 with the film the other side up (2026-12-08 00:09)

The pass above was of film that lay emulsion down, which this scanner does
not have in focus (["The film the other side up"](pictures.md#the-film-the-other-side-up-2026-12-07-2318)). The same pass with the
emulsion up: `scan --dpi 7200 --exposure 2 --mirror` after `load`,
`local/scans/20261208-flip-7200`. **[hw]**

- 72437 lines of 72437, the pass 811.2 s, the holder back 15.5 s after the
  last data, the quit move 0.915 s. Gain codes 28, 12, 22, offsets 25, 35,
  31; dark lines at exposure 2 +3.2, +2.6, +2.6 counts. Six frames, frame 1
  lines 7082 to 17294.
- Spectrum along the holder as above (frame 1, lines 8000 to 16191, Hann
  windows of 1024, every fifth pixel of 1375 to 3874, the mirror of 1500 to
  3999), amplitude in counts, red, green, blue; the floor is 394, 235, 198:

  | cycles a line | lines per inch | emulsion down (`194603`) | emulsion up |
  |---|---|---|---|
  | 0.15 to 0.20 | 2160 to 2880 | 419, 273, 204 | 1174, 433, 404 |
  | 0.20 to 0.25 | 2880 to 3600 | 409, 249, 200 | 634, 303, 281 |
  | 0.25 to 0.30 | 3600 to 4320 | 402, 240, 199 | 421, 250, 222 |
  | 0.30 to 0.35 | 4320 to 5040 | 394, 236, 198 | 395, 236, 203 |
  | above 0.35 | above 5040 | 394, 235, 198 | 395, 235, 199 |

- So with the film in focus there is detail beyond 3600 lines per inch along
  the holder, but little: 6 to 12 % above the floor in amplitude between
  3600 and 4320, nothing above. The pass does not double the resolution.
- Just below the limit of 3600 the pass keeps more than a pass at 3600 of
  the same side at the same exposure (`20261207-231837`: 514 and 445, 268
  and 253, 236 and 222 in its two top bands, 0.40 to 0.50 cycles a line,
  floor 399, 236, 198): in red about 3.4 times the power above the floor. A
  line of a pass at 3600 is smeared by the holder's travel over a whole
  line, a line at 7200 over half of one.
- The pictures do not keep this: they average two lines to one pixel.
  Keeping it would take pictures with 7200 lines along.
- Not checked: that frame 1 is the same frame of the film in both passes at
  7200 (the comparison is of grain, not of a place); the frames themselves
  were not looked at.
