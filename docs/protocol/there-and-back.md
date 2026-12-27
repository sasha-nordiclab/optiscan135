# Passes backwards, and several passes of a frame

The holder read on its way back too, several passes of one frame with different exposures, and what their join keeps.

Part of the [protocol notes](../protocol.md); the marks in square brackets that say where a statement comes from
are explained there.

## A pass backwards (written 2026-12-07, run once that day)

`optiscan backtest` (`optiscan/plustek/trials/backtest.py`), a trial, not a vendor sequence; run once
on the scanner (below).

Known:

- Reverse motion is proven for feed moves only. The second move of the holder
  load has MTRREV (reg 0x02 = 1c) and the chip stops it by itself at the home
  sensor (["Holder moves"](holder.md#holder-moves)). The moves at start and at quit have BACKSCAN (reg
  0x09 = 08) with reg 0x02 = 18, and run outwards. MTRREV is bit 2 of reg 0x02,
  BACKSCAN bit 3 of reg 0x09. The vendor driver uses BACKSCAN
  (`CScan::StartMove`) for positioning moves only.
- A scan-type start with MTRREV has never been sent, by the vendor driver or
  by this driver. The pass has reg 0x02 = 30 (AGOHOME | MTRPWR) and the chip
  brings the holder home by itself after the last line.

The sequence, one calibration (as in ["Frame by frame"](passes.md#frame-by-frame-written-2026-12-07-run-that-day-by-frametest-and-once-by-scan---plan)): pass 0 forward over
`--lines` lines (default 1600) from `--first-line` (default 3338), the chip's
own return; pass 1: the fast move to `first_line + lines`, the same pass with
reg 0x02 = 34 (the pass's 30 plus MTRREV) and nothing else changed, the same
wait for the return, then `quit`. Exposure 2 for both (`--exposure`), gain
codes as the frame-by-frame scan has them. On the model of the scanner
(`tests/driver/test_backtest.py`) the transfers of the two passes differ in the feed
length of the move and in reg 0x02 = 34 for 30 in the pass registers; reg
0x02 is written back to 30 after the pass.

Safety bound, checked before anything is sent: `first_line + 2 x lines` within
the lines of a whole pass at 3600 dpi. If the scanner ignores the direction
bit and runs the pass forward from `first_line + lines`, the holder stays
inside the travel of an ordinary whole pass.

Not known: see the end of ["The pass backwards on the scanner"](#the-pass-backwards-on-the-scanner-2026-12-07-2053). If the holder
is not at the home sensor afterwards the run ends and the owner must switch
the scanner off and on and run `eject`.

`python3 tools/trials/backtest.py <directory>` reads `frame-1.raw` (forward) and
`frame-2.raw` (backward): per channel the shift along the holder (+-200 lines)
and across (+-4 pixels) at which the second pass, turned round along the
holder, best matches the first, the correlation there, and for comparison the
best correlation without turning it round; then one line: ran backwards, ran
forwards or no match (match: correlation 0.25, lead over the other 0.2). A pass
that ran forwards from the far end covers other lines and shows neither. The
shifts are expected equal in the three channels (a channel is compared with
itself; its sensor row sits at the same place in either direction); the
offsets between the channels, which change sign in a backward pass, are not
seen by it.

Why BACKSCAN is not tried for the pass: with AGOHOME set it is not known which
way the chip's own return would then go.

What it would be good for: only the join of a short and a long exposure of one
frame (item 3 of ["Planned"](exposure.md#planned-2026-12-07-not-written)). The second pass would start where the first ended,
which saves the return and the move per frame: 3 to 25 s against a frame's pass
of 93 s.

### The pass backwards on the scanner (2026-12-07 20:53)

`start`, `load`, then `optiscan backtest` with the defaults, film in the holder;
`local/scans/20261207-205331-backtest`. **[hw]**

- Ran to the end at the first attempt. Gain codes 4, 0, 0; dark lines at
  exposure 2: +2.1, +1.9, +1.8 counts.
- Pass 0 (forward): move 1.6 s, pass 17.9 s, holder back 2.4 s after the last
  data. Pass 1 (reg 0x02 = 34): move 2.2 s, pass 17.9 s, 1600 lines of 1600,
  holder back 1.7 s after the last data. After it 0x01 = 22, 0x02 = 30,
  0x03 = 20, 0x09 = 00, 0x100 = f0, 0x101 = f8, as after any pass; `quit`
  then moved 0.918 s.
- So a scan-type start with MTRREV gives data, the holder moves backwards
  during it, and the chip (AGOHOME) goes on to the home sensor afterwards. The
  shorter return (1.7 s against 2.4 s) fits a pass that ended 1600 lines
  nearer the sensor.
- `tools/trials/backtest.py`: the second pass turned round matches the first at a
  shift of -75 lines, 0 pixels, alike in all three channels (correlation of
  the across-pixel difference 0.54, 0.47, 0.35 red, green, blue over the whole
  strip; unflipped 0.03, 0.02, 0.02). Line j of the turned-round backward pass
  shows what line j + 75 of the forward pass shows: the backward pass lies 75
  lines (0.53 mm) further in than asked. Backlash of the transport, lines of
  the ramp, or both: not known.
- The shift is not constant along the holder. In blocks of 200 lines (green)
  it goes from -73 at forward lines 175-375 to -75 (375-775), -79 (775), -81
  (975), -82 (1175), -80 (1375), correlations 0.61, 0.62, 0.76, 0.74, 0.69,
  0.66, 0.54: about 9 lines over 1200, 0.7 %. The two directions do not have
  quite the same line pitch, or the slack is taken up gradually. A join of two
  passes in opposite directions would have to find the shift locally, not once.
- The shift is the same in the three channels, as it must be: a channel is
  compared with itself and its sensor row sits at the same place whichever way
  the holder moves. What changes sign in a backward pass (once turned round) is
  the offset between the channels, which this comparison does not see.
- What the author heard and saw during the backward pass: not asked yet.

Not known: the cause of the 75 lines and of the drift; other exposures. The
offsets between the channels are measured, see ["There and back on the scanner"](#there-and-back-on-the-scanner-2026-12-07-2110)
(2026-12-07 21:10); so is a backward pass starting where a forward one stopped,
and whether the shift repeats within a run.

### There and back without the return (written 2026-12-07, run once that day)

Not the vendor's sequence. `optiscan/plustek/trials/backtest.py` `sweeps`, run with
`optiscan backtest --sweeps 2,2,2,2` (one exposure per pass, at least two, each
one of the exposures of a pass), `optiscan/plustek/sequences/framescan.py` keys "stay" and "here".
One calibration, then passes over the same lines, forward and backward in
turn, with no return to the home sensor and no fast move between them.

Reg 0x02 of the pass by direction and AGOHOME:

| | with AGOHOME | without (stay) |
|---|---|---|
| forward | 30 (the vendor's) | 10 |
| backward | 34 (run once, above) | 14 |

The sequence for four passes: calibration; fast move to the first line; pass 0
(forward, 10); wait for the motor to stop and read reg 0x101 once, write
nothing; `003=30` (every pass ends with `003=20`); pass 1 (backward, 14);
the same wait; `003=30`; pass 2 (forward, 10); the wait; `003=30`; pass 3
(backward, 34): the last pass has AGOHOME, so the chip brings the holder home
from the end of the pass (from the far end if the count is odd). No table is
uploaded between the passes but what a pass uploads itself; the shading table
is sent again where the exposure changes. The run requires reg 0x100 & 3 = 0
within 3 s of the last data, then reg 0x101 with the motor bit and the loader
bit clear (feed-finished either way); else it stops the motor and ends.

Not known: see the end of ["There and back on the scanner"](#there-and-back-on-the-scanner-2026-12-07-2110).

`--pause SECONDS` (written 2026-12-07 at the author's suggestion that a pause
before reversing might remove the offset; run once, see ["There and back with a pause before each reversal"](#there-and-back-with-a-pause-before-each-reversal-2026-12-07-2133)): with
`--sweeps`, each pass that starts where the last one stopped waits that long,
with the motor stopped and nothing written, before its `003=30`; the pause is
recorded as "pause_seconds" in the pass result. The first backward trial
already had a fast move of about a second or more between the passes and
still showed 75 lines.

### There and back on the scanner (2026-12-07 21:10)

**[hw]** `optiscan backtest --sweeps 2,2,2,2` after start and load, film in the
holder, `local/scans/20261207-211026-backtest`; ran to the end at the first
attempt. Gain codes 3, 0, 0; dark lines at exposure 2: +1.8, +2.0, +1.6 counts.

- Pass 1 forward, reg 0x02 = 10: fast move 1.6 s, pass 17.9 s. The motor was
  stopped at the first read after the last data (0.0 s); reg 0x101 read d0.
- Pass 2 backward (0x14) from there: 17.9 s, stopped at once, d0. Pass 3
  forward (0x10) from there: 17.9 s, d0. Pass 4 backward with AGOHOME (0x34):
  18.0 s, holder back 1.7 s after the last data. Then 0x01 = 22, 0x02 = 30,
  0x03 = 20, 0x100 = f0, 0x101 = f8 as after any pass; `quit` moved 0.919 s.
  Every pass gave its 1600 lines.
- So without AGOHOME the chip stops the motor after the last line and leaves
  the holder there; reg 0x101 there is d0 (loader bit clear, feed-finished
  clear, lamp off after 003=20). A pass can start from there in either
  direction with only 003=30 written first.
- `tools/trials/backtest.py` (shift in lines along the holder, pixels across;
  correlation of the across-pixel difference, red green blue):
  - pass 2 against pass 1, turned round: -91, 0; 0.57, 0.50, 0.37. Green in
    blocks of 200 lines from line 300: -91, -93, -91, -86, -85, -86.
  - pass 4 against pass 1, turned round: -91, 0; 0.56, 0.49, 0.36. Blocks:
    -91, -92, -90, -86, -85, -86.
  - pass 3 against pass 1 (both forward): -2, 0; 0.69, 0.65, 0.46. Blocks: -2,
    -2, -2, -1, -1, -1.
  - pass 4 against pass 2 (both backward): 0, 0; 0.71, 0.69, 0.48. Blocks all
    0 (one +1).
  - Edge between the holder's bar and the picture, line (backward passes
    turned round), red green blue: pass 1 259.2 247.3 235.6; pass 2 168.5
    156.7 144.9; pass 3 256.3 244.6 233.0; pass 4 169.0 157.1 145.2.
    Red-green +12.0, +11.9, +11.7, +11.9; blue-green -11.7, -11.8, -11.6,
    -11.8.
- Reading:
  - Each direction repeats itself: backward on backward to 0 lines with the
    correlation of two forward passes, forward on forward within 1-2 lines
    (pass 1 came after the fast move, pass 3 after a backward pass).
  - Backward against forward lies 91 lines (0.64 mm) further in, the same in
    both pairs and block for block; with the fast move before the backward
    pass (the first trial) it was 75. So the offset between the directions is
    a fixed property of the transport in one run (slack and ramp), not chance.
  - It is not constant along the strip: 5-7 lines over 1000, here falling in
    size towards higher lines where in the first trial it grew (-73 to -82). It
    repeats within the run (pass 2 and pass 4 alike), so it is not a
    difference of line pitch between directions in general; cause not known. A
    join of a forward and a backward pass must find the shift locally; two
    passes in the same direction need next to none.
  - The offsets between the channels of a backward pass turned round are those
    of a forward pass (+11.9, -11.8 against +12.0, -11.7); as recorded they
    have the opposite sign. So a backward pass turned round can be brought to
    one line like any other. This was also read from the stored first trial
    (+11.8 / -11.8 against +11.6 / -11.7).
- What the author heard and saw: not asked yet.

Not known: the cause of the 91 / 75 lines and of the change along the strip;
whether 91 repeats in another run and at other exposures and lengths; passes of
different exposures there and back (only 2,2,2,2 run; tried since, see below); more than 1600 lines (tried since, see below);
whether reg 0x02 = 10 left for long heats the motor (MTRPWR stays on between
the passes).

What `python3 tools/trials/backtest.py <directory>` is meant to answer, from which
pair:

- forward against forward (pass 3 against pass 1) and backward against
  backward (pass 4 against pass 2): does a direction repeat itself, in shift
  and in correlation;
- backward against forward twice (passes 2 and 4 against pass 1): is the 75
  lines repeatable, and is it there without the fast move in between (then it
  is backlash of the holder; if it is gone, it was the ramp of the fast move or
  the chip's return);
- the blocks of 200 lines in green: the drift of about 9 lines over 1200, and
  whether it is the same each time;
- the edge of the holder's bar to a tenth of a line per channel and pass: the
  offsets red-green and blue-green, which change sign as recorded in a backward
  pass and stay equal along the holder if the sensor rows are fixed. The stored
  run above gives +11.6 / -11.7 lines forward and, turned round, +11.8 / -11.8
  backward, so as recorded the signs do flip.

If the holder stays inside (the run ends with the motor stopped, or reg 0x101
reads something unexpected): switch the scanner off and on, then `eject`.


### There and back over a whole frame with two exposures (2026-12-07 21:23)

Command `backtest --sweeps 2,6 --lines 5500`, run once, output
`local/scans/20261207-212350-backtest`. Film in the holder. The first `load` of
that session failed in the known way (reg 0x101 d9, f9, f8 on the forward move;
see "Two loads that failed" in ["Holder load"](session.md#holder-load)); after a power cycle, with `load` started before
the holder was pushed in, it passed.

- Calibration: gain codes [4, 0, 0], offsets [37, 40, 41]. Dark lines at
  exposure 2: +2.4, +2.2, +1.8 counts against exposure 1 (R, G, B), scan
  1.51 s; at exposure 6: +11.1, +10.0, +8.2 counts, scan 4.39 s.
- Pass 1: exposure 2, forward, reg 0x02 = 10, lines 3338..8837, fast move
  1.6 s, pass 61.6 s, motor stopped at once, reg 0x101 = d0.
- Pass 2: exposure 6, backward from where pass 1 stopped, reg 0x02 = 34, pass
  184.8 s, holder back at the home sensor 2.1 s after the last data. State
  after: 002=30 003=20 101=f8, then `quit` (move 0.915 s).
- So a pass of 5500 lines works there and back, and the two directions may
  have different exposures (first time both were tried).
- `tools/trials/backtest.py`: the backward pass turned round against the forward one:
  shift (-87 lines, -1 pixel) in all three channels, correlation red 0.404,
  green 0.461, blue 0.339 (different exposures, so lower than with equal
  ones); unflipped correlation 0.01-0.02; verdict: ran backwards.
- Green shift per 200-line block along the frame (first line: lines, pixels):
  300: -88, -1; 500: -87, -1; 700: -87, -1; 900: -86, -1; 1100: -88, -1;
  1300: -86, -1; 1500: -87, -1; 1700: -86, -1; 1900: -85, -2; 2100: -84, -2;
  2300: -83, -2; 2500: -84, -2; 2700: -84, -2; 2900: -83, -2; 3100: -84, -2;
  3300: -83, -2; 3500: -82, -1; 3700: -85, -1; 3900: -88, -1; 4100: -89, -1;
  4300: -91, -1; 4500: -93, -1; 4700: -91, -1; 4900: -87, 0; 5100: -86, 0;
  5300: -84, 0 (the block at 100 found no match, correlation 0.11). Along the
  frame the shift wanders between -82 and -93 lines, not monotonically (so not
  a plain scale error), and across it is 0 to -2 pixels: the first time a
  shift across was seen (earlier trials over 1600 lines: 0).
- Edge of the largest step, centre strip, turned round: forward red 5320.3
  green 5308.0 blue 5296.5 (red-green +12.3, blue-green -11.5); backward red
  5235.9 green 5223.6 blue 5211.8 (red-green +12.3, blue-green -11.8). The
  channel offsets are again the same after turning round.
- For the join of two exposures: the shift must be found locally in both
  directions (lines and pixels), in blocks of a few hundred lines; blocks with
  too little picture give no match and need the value of their neighbours.

Not known: the cause of the offset and of its wander; whether it repeats from
run to run. What the author heard and saw: not asked.


### There and back with a pause before each reversal (2026-12-07 21:33)

Command `backtest --sweeps 2,2,2 --pause 5`, run once, output
`local/scans/20261207-213349-backtest`. Film in the holder, 1600 lines from
3338.

- Calibration: gain codes [3, 0, 0], offsets [38, 41, 41]. Dark lines at
  exposure 2: +2.6, +2.1, +1.8 counts, scan 1.49 s.
- Pass 1 forward (move 1.6 s, pass 18.0 s, motor stopped at once, reg 0x101 =
  d0); 5 s pause with nothing written; pass 2 backward (18.0 s, stopped at
  once, d0); 5 s pause; pass 3 forward (17.9 s), holder back at the home
  sensor 2.4 s after the last data. State after: 002=30 003=20 101=f8, then
  `quit` (move 0.915 s).
- Pass 2 turned round against pass 1: red (-86, 0) correlation 0.608, green
  (-86, 0) 0.532, blue (-85, 0) 0.391 (lines, pixels). Green blocks (first
  line: lines): 300: -86, 500: -89, 700: -87, 900: -87, 1100: -85, 1300: -84,
  all 0 pixels across (block 100 found no match, correlation 0.12).
- Pass 3 against pass 1: (-1, 0) in all channels, correlation 0.694, 0.661,
  0.463; blocks 0, -2, -2, -1, -1, -1, -1.
- Edge of the largest step: pass 1 red 212.5, green 200.5, blue 189.2; pass 2
  turned round 127.8, 115.8, 103.8; pass 3 211.6, 199.6, 188.2. The edge moved
  84.7 lines between the directions and 0.9 between the two forward passes.
- A 5 s standstill before reversing does not remove the offset between the
  directions: 86 lines against 91 without a pause (21:10 run) and 87 over the
  whole frame (21:23 run). The 5 lines of difference are within the wander
  seen along a frame, so no effect of the pause is shown. The offset is
  therefore not the holder still settling; the cause is still unknown
  (untested guesses: backlash in the drive, or lines beginning after the
  motor's acceleration, which would shift each direction its own way).


## Exposure per colour by passes there and back (written 2026-12-07, run once that day on one frame)

The aim: every colour of every frame with as much light as it can take. The
chip's own exposure per colour reaches only 1.5 times between the channels
(["Exposure per colour"](exposure.md#exposure-per-colour-read-2026-12-07-tried-once-that-day)), so the light is given by whole passes instead. Not the
vendor's sequence. Everything at 3600 dpi in quarter steps: more lines along
(7200) add no detail, and there is no pass at sensor speed 1.

1. `optiscan prescan` (or `optiscan meter <pass.raw> --out <dir>`): per frame the
   longest exposure of each colour, `meter.channel_exposures`: the longest n of
   1, 2, 3, 4, 6, 8, 12 with (thinnest place of the picture as a share of open
   light) x n x (open light at gain code 0: 28900, 38700, 32600 counts) <= 0.9
   x 50000 counts, where a pixel runs full (["The sweep on the scanner"](exposure.md#the-sweep-on-the-scanner-2026-12-07)). Worked
   out, not measured on film beyond the frame test. `prescan.json` gets
   `pass.channel_exposures` and `pass.sweep` (the distinct values, ascending)
   per frame. The stored prescan `local/scans/20261207-202305-prescan` gives 3,
   4, 12 for five frames and 3, 4, 8 for frame 4: 56.7 minutes of passes for
   the six frames, against about 12 for `scan --plan`.
2. `optiscan scan --plan <dir> --per-channel [--channel-exposures R,G,B]`
   (`framescan.ChannelPasses`, `frame_sweeps`): one calibration, then per frame
   a group of passes as `backtest --sweeps` has them: the fast move, a forward
   pass at the shortest exposure (no colour clipped: the baseline, what one
   exposure for all gives), then backward and forward in turn at the longer
   ones without the return, the chip's return after the last. `frame-N.raw` is
   pass N over all frames; `passes.json` has "frame", "pass_of_frame",
   "reverse", "exposure" per pass. A backward pass may now end at the last line
   of a whole pass (before: `first_line + lines` within it), else the last
   frame could not be swept; `backtest` keeps its bound of twice the lines.
   Tested on the model scanner only, which does not model the direction. New
   against what ran: several groups in one run; exposures 3, 4, 8, 12 inside a
   group; motor power on through a group of about 10 minutes (longest so far
   62 s + 185 s).
3. `python3 -m optiscan.picture.merge <dir> [--sheet] [--passes 1,2,3]`: per frame the
   reference is the pass with the shortest exposure; every other pass is turned
   round if backward, aligned, scaled and given its weight as in ["Joining a
   short and a long exposure"](exposure.md#joining-a-short-and-a-long-exposure-written-2026-12-07); merged = sum(w x E x y) / sum(w x E) with the
   reference at w = 1, so a colour uses the light of every pass in which it is
   not clipped. `merged-<frame>.raw` and `merged.json`; `--force` is gone
   (equal exposures average). The comparison with the baseline is in
   `merged.json` and printed: light gained per colour, noise of the dense
   places before and after, and what the light alone would give;
   `--sheet` writes `compare-<frame>.png`, the densest flat place of each
   colour, baseline left and merged right, same linear stretch.

The new join on the stored runs (noise of the dense places, merged against the
pass at exposure 2, red green blue; then what the light alone predicts):

| run | passes | noise | light alone |
|---|---|---|---|
| `20261207-212350-backtest` | 2, 6 | x0.77, x0.91, x0.77 | x0.50 |
| `20261207-213349-backtest` | 2, 2, 2 | x0.71, x0.79, x0.71 | x0.58 |
| `20261207-211026-backtest` | 2, 2, 2, 2 | x0.65, x0.81, x0.71 | x0.50 |

Fits and the red clip level of the 2, 6 pair are those of the old tool (a
1.035, 1.039, 1.045, clip 36212). The gain stays short of the light's because
the grain of the film is in every pass. Not known: whether the ceiling of
50000 counts holds on film per colour (the frame test had red cut at 6, green
at 12 with the thin places of that stretch); the fitted offset b of a clipped
pass was wrong in a synthetic test (+141 for -20) with a and the clip level
right; the join does not use the window across.

### One frame on the scanner (2026-12-07 22:06)

**[hw]** After a power cycle: `start`, `load`, `prescan`
(`local/scans/20261207-220528-prescan`: six frames, 3, 4, 12 for each), then
`scan --after-pass --plan <prescan> --per-channel --frames 1`
(`local/scans/20261207-2206-perchannel`). Ran to its end at the first attempt.

- Gain codes 7, 0, 0, offsets 39, 42, 42. Dark lines against exposure 1 (red,
  green, blue): +4.0, +3.5, +2.9 counts at 3; +6.0, +5.2, +4.5 at 4; +21.0,
  +18.7, +15.6 at 12.
- Pass 1 forward at 3: move 1.6 s, 93.1 s, stopped at once, reg 0x101 = d0.
  Pass 2 backward at 4 from there: 124.1 s, d0. Pass 3 forward at 12 from
  there: 372.1 s, holder back 4.9 s after the last data. 5537 lines each.
  After: 002=30 003=20 101=f8; `quit` moved 0.915 s. So exposures 3, 4 and 12
  work inside a there-and-back group, and motor power on for about 10 minutes
  did no harm that the registers show. What the author heard: not asked.
- Join (`optiscan/picture/merge.py --sheet`): pass 2 turned round lies 80.0 to 93.2 lines
  off (26 of 27 blocks match), a 1.003, 1.011, 1.013, no channel clipped.
  Pass 3 lies 1.0 to 3.1 lines off; only 16 of 27 blocks match (green, which
  the search uses, is clipped in the thin places); blue a 1.058, not clipped;
  green clips at 14338, red at 17314 (in the scale of the reference).
- Pass 3 against pass 1 by level, block means: blue 1.051 to 1.059 at every
  level; green 1.035 at 10432 falling to 0.672 at 20392; red 0.848 at 19818
  falling to 0.366 at 45426. So at exposure 12 red is past its ceiling in the
  whole picture (the densest tenth of the picture is at 17159) and adds
  nothing, green is used in the dense half only, blue everywhere. The fitted
  a of red in pass 3 (0.817) is of the bar and the frame's edge, not of film.
- Light against the pass at 3 alone, in the picture: red x2.35 (passes 3 + 4),
  green x2.4 in thin and middle places and x5.7 in dense ones, blue x6.33.
- Noise of 32 x 32 blocks of film (pixel-to-pixel difference across, over
  root 2), merged against the pass at 3, with what the light alone would give:

| | dense | middle | thin |
|---|---|---|---|
| red | x0.84 (0.64) | x0.87 (0.65) | x0.86 (0.65) |
| green | x0.85 (0.42) | x0.85 (0.65) | x0.81 (0.64) |
| blue | x0.75 (0.40) | x0.67 (0.40) | x0.57 (0.40) |

- Read with noise of the light falling as the root and grain staying: the
  scanner's share of the variance in the pass at 3 was about 48 % in red, 34 to
  59 % in green, 52 to 80 % in blue; in the join about 28 % in red, 8 % (dense)
  to 37 % (thin) in green, 15 % (dense) to 39 % (thin) in blue. Not separated
  from this: the join resamples passes 2 and 3 between two lines, which lowers
  the fine grain along the holder as well as the noise.
- Found by this run and changed: the tool's noise figures and its sheet were
  taken where the most passes were unclipped, which is the opaque bar of the
  holder; they are now taken on film in three bands of level.
- The meter's ceiling was too generous for green: it gave 4 for green alone
  and green at 12 is clipped in half the picture, as planned for (the join
  drops it there), but red gains nothing from the 372 s of pass 3.

### What the join keeps of the grain (2026-12-07)

Measured on `local/scans/20261207-211026-backtest` (passes 2, 2, 2, 2: forward,
backward, forward, backward; 1024 lines from 300, 2048 pixels in the centre) by
a one-off script, not a tool in the repo. The spectrum of what is on the film
(grain and picture, the scanner's noise cancelled) is the cross-spectrum of
passes 2 and 4, which lie on each other to 0 lines with no resampling. A pass
brought onto another's lines by the join's shift map and crossed with an
untouched pass gives that spectrum times what the resampling and the remaining
misfit keep (amplitude). Kept along the holder, in eight equal bands of 0 to
0.5 periods per pixel, green (red and blue within 0.05 to 0.1 of it):

| | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|
| forward onto backward, linear (the join) | 1.00 | 0.89-0.91 | 0.72-0.74 | 0.52-0.57 | 0.33-0.40 | 0.20-0.25 | 0.19-0.25 | 0.28-0.33 |
| forward onto backward, Lanczos 3 | 1.00 | 0.91-0.93 | 0.78-0.81 | 0.62-0.68 | 0.42-0.51 | 0.27-0.32 | 0.23-0.30 | 0.34-0.44 |
| forward onto forward, linear | 1.00 | 1.02 | 1.02 | 1.00 | 0.95 | 0.90 | 0.93 | (1.17) |
| forward onto forward, Lanczos 3 | 1.00 | 1.05 | 1.11 | 1.18 | 1.25 | 1.30 | 1.41 | (1.68) |

Across the holder everything keeps 0.90 to 1.00. The last band holds 1 to 3 %
film in a pass and is not to be trusted.

- A pass in the other direction does not lie on the reference to a fraction of
  a line: with an interpolation that loses nothing itself (Lanczos) a third of
  the amplitude is gone at 0.2 periods per pixel and two thirds above 0.3. A
  jitter of about 0.6 lines between the directions would do it; the shift map
  has one value per 200 lines.
- Two passes in the same direction join with no loss (Lanczos) or 5 to 10 %
  above 0.25 periods per pixel (linear).
- The forward pair has more fine structure along than the backward pair that
  serves as the reference (ratios above 1): a backward pass looks softer
  along. One run; not looked into.
- For the frame of 22:06 (reference forward 3, backward 4, forward 12) this
  means at 0.19 to 0.25 periods per pixel about 0.75 of the grain's amplitude
  kept in red and in the thin places of green (3 + 4 of 7 units of light from
  the backward pass), about 0.91 in blue. So part of the fall in "noise" there
  is grain lost, in red most of all.
- Consequence: to keep the grain, join passes of one direction only. The way
  back to the frame's start costs about 5 s per pass (chip's return and fast
  move) against passes of 93 to 372 s, so there-and-back saves almost nothing.

### There and back in the editor (written 2026-12-12, not run on the scanner)

Replaced on 2026-12-13 by the plan from wherever the holder stands (`framescan.from_where`); `there_and_back` and
`chain_sweeps` were removed from the code on 2026-12-22. What follows is the record of the first way.

The author's choice of 2026-12-12, against the consequence above: in the editor the later passes of a frame
(OptiScan) run back and forth, so that the holder no longer comes out to the home sensor and in again between
them. `framescan.there_and_back` (3600 dpi only; Ultra 7200 and the preview keep `chain_sweeps`): the first
exposures forward over a run of frames next to each other, every pass but the last of the whole group with "stay";
the second exposures backward over the same lines from the last frame to the first ("reverse", "here"); the third
forward again; the chip's return after the last pass. Where the frames with a further exposure are not the same as
before, or not next to each other, the holder comes home and they are passed forward as before.

- New against what ran (2026-12-07: one frame, sensor speed 2, quarter steps, exposures 2 and 6): a backward pass
  at sensor speed 1 (`WideFramePasses` refused it before), in eighth steps, over several frames in one run, and with
  the exposures up to 12.
- The two rows of the sensor: forwards the even pixels are taken from `ROW_LINES` lines earlier
  (`wide.corrected`); for a backward pass `wide.develop(reverse=True)` takes them from as many lines later. Worked
  out from the direction alone, not seen: if it is wrong, a backward pass shows a comb of two lines at edges.
- The join is `optiscan/picture/merge.py` as before: a backward pass is turned round and laid on the first by blocks. What is
  lost of the finest detail is in the table above.
- The live strip shows a backward pass from the far end of the frame down, its lines placed without the shift of
  82 to 93 lines.

### `scan --plan --ultra`: two forward passes per frame (written 2026-12-07, run once that day, see below)

At the author's wish: a mode against the scanner's noise in blue that keeps the
grain. Per frame two plain forward passes, each with its fast move and the
chip's return (`frame_sweeps(..., forward=True)`, as the frame test ran
passes): the first at the shortest of the frame's exposures per colour (the
ordinary pass), the second at blue's (`pass.channel_exposures` of the prescan,
or `--channel-exposures R,G,B`; `--frames` picks frames). `optiscan/picture/merge.py`
joins them. Changed in the join with it: Lanczos 3 over six lines along the
holder instead of two lines, and a pass is used whole only below 0.50 of its
clip level and not above 0.65 (0.85 / 0.95 before: a channel reads low well
before it clips, which gave a green cast and streaks along the holder in the
thin places of the 22:06 frame, block means 4.1 of 255 off in the positive;
0.5 after).

Not run as a sequence, but the two forward passes of the 22:06 frame (1 at 3,
3 at 12) are what it would give; `merge.py --passes 1,3` on them:

- Blue: 99.9 % of the pixels from both passes, light x5.0; noise of film
  blocks x0.83 (dense), x0.73, x0.65 (thin) of the single pass. Red: nothing
  (pass 3 past its ceiling). Green: nothing to speak of (x0.99 in the dense
  places; with the cautious limit pass 3 is used for 39 % of the pixels).
- In the positive made with the single pass's numbers (noise in 1/255, single
  -> joined): blue 11.7 -> 5.7 in the shadows, 7.8 -> 5.0 in the middle, 6.3
  -> 5.2 in the lights; red and green unchanged; luminance unchanged; blue
  minus green x0.64, x0.74, x0.89. Block means within 0.2 of 255 (blue 1.3).
- Against the there-and-back join of the same frame (blue x0.57 to x0.75 in
  film blocks): part of that was the grain lost by the backward pass and the
  two-line interpolation, not noise.
- Exposure per frame gained nothing on this strip: every frame has clear film
  in the picture (thinnest places 46229 to 48755 red), so all six get the same
  exposures. It would matter only for a frame dense all over.

### Ultra on the scanner: 3 + 12 and twice 3 (2026-12-07, each run once)

**[hw]** Both after a power cycle, `start`, `load`, `prescan`, frame 1 only;
both ran to their end at the first attempt, the quit move 0.915 and 0.916 s.

- `scan --after-pass --plan <prescan> --ultra --frames 1`
  (`local/scans/20261207-ultra`): gain codes 7, 0, 0; pass at 3: move 1.6 s,
  93.0 s, holder back 4.1 s after the last data; pass at 12: move 1.6 s,
  372.2 s, back after 4.9 s. The second pass lies 2.2 to 3.3 lines off the
  first. Blue a 1.057, not clipped; green clip 14344, red 17328.
- `... --ultra --repeat 2 --frames 1` (`local/scans/20261207-repeat2`;
  `--repeat N`, 2 to 8: N forward passes at the frame's ordinary exposure
  instead of the pair): two passes at 3, 93.1 s each, back after 4.1 s. The
  second lies 0.0 to 1.4 lines off, all 27 blocks match, a 0.999, 0.999,
  1.002, b +1.

Noise in the positive made with the single pass's numbers, joined over single
(shadows, middle, lights of the picture):

| | 3 + 12 (465 s of passes) | 3 + 3 (186 s) |
|---|---|---|
| red | 0.97, 0.98, 1.00 | 0.78, 0.89, 0.89 |
| green | 0.98, 1.00, 1.01 | 0.80, 0.90, 0.94 |
| blue | 0.49, 0.64, 0.82 | 0.73, 0.80, 0.87 |
| luminance | 0.99, 1.00, 1.00 | 0.82, 0.92, 0.94 |
| red minus green | 1.00, 1.00, 1.00 | 0.78, 0.85, 0.91 |
| blue minus green | 0.64, 0.75, 0.91 | 0.72, 0.78, 0.87 |

Noise of film blocks in the negative: 3 + 12 blue x0.82, x0.73, x0.65 (dense,
middle, thin), red and green x1.00; 3 + 3 red x0.89, x0.93, x0.87, green
x0.94, x0.94, x0.91, blue x0.89, x0.85, x0.82, where the light alone would give
x0.71. Block means of the positive within 0.15 (3 + 12; blue 1.2) and 0.13
(3 + 3; blue 0.27) of 255.

Changed in the join by the second run: a pass no longer exposed than the
reference is used everywhere (the cautious limit had left the thin places of
red, above 0.65 of full scale, to the reference alone).
