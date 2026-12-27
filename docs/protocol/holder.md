# The holder and the motor

How the holder is moved: the sensors that tell where it stands, the tables the motor runs up by, the size of a step and the speed of the moves without a picture, stopping the motor.

Part of the [protocol notes](../protocol.md); the marks in square brackets that say where a statement comes from
are explained there.

## Holder moves

The trace has four holder moves and eight short scan-type starts (calibration
and the scan). Each holder move: write reg 0x02 and FEEDL (with `0xae = 00,
0xaf = ff`), send the same 512-byte table twice (to 0x1000c000 and 0x10010000,
each announced by a `0x82` descriptor, each followed by a read of `0x8e` index
0x18 that returns 02), write `0x0f = 01`, poll 0x101 until MOTORENB clears.

| t, s | When | 0x09 | 0x02 | Steps | 0x101 during the move | Duration |
|---|---|---|---|---|---|---|
| 1.05 | app start, holder at the slot | 08 | 18 | 6690 | d9, f9, ends f8 | 1.67 s |
| 25.71 | after signal 0x08 | 00 | 18 | 6690 | d9, HOMESNR drops at 0.70 s (d1), f1, ends f0 | 1.68 s |
| 27.39 | right after | 00 | 1c | 71490 | d1, HOMESNR returns at 1.01 s (d9), ends d8 | 1.12 s |
| 634.50 | app quit | 08 | 18 | 3090 | d9, f9, ends f8 | 0.92 s |

Reading of this, not yet tested by sending anything (since 2026-12-07 all four moves have been sent:
["On the scanner, with a holder"](session.md#on-the-scanner-with-a-holder-2026-12-07), ["Holder load"](session.md#holder-load), ["Quit after a scan"](session.md#quit-after-a-scan)):

- Load is two moves. The first runs its full 6690 steps and the loader sensor
  changes on the way. The second has MTRREV set and a step count far larger
  than it uses: it stops 0.12 s after the sensor comes back, without FEEDFSH.
  So the second move ends on the sensor, not on the count.
- The moves at start and at quit have BACKSCAN set and run their full count
  with the sensor unchanged.
- After the start-up move the driver writes `0x09 = 00` and
  `0x02 = 58, FEEDL = 1`.

The table is 256 little-endian 16-bit step periods, falling from 60606 to 833
(an acceleration ramp). The three moves of the first minute use one table; the
move at quit uses another (37878 down to 520), sent after the scan changed the
clock settings. The captured tables are in
`captures/2026-12-06-usbtrace-3600/bulk-out/` (out-00 and out-15); how the
driver computes them is in ["Motor tables"](#motor-tables) below.

### Motor tables

`CAsic::GetMotorTable` (with `GammaCurve`, `ConvertPPS`, `MotorUnitTime`,
`PixelClock`; the scan clamp in `SetSTEPNO`) builds every table from
`Motor/Curve = 30,3000,180`. `optiscan/plustek/chip/motor_tables.py` has it as `curve_table`;
it gives the three captured tables entry for entry. **[mac]**, checked against
**[trace]**.

- The curve is in steps per second: top speed 3000 full steps/s, shifted by
  the step select (reg 0xa0 = 09: half steps for fast moves and the scan), so
  6000 half steps/s; for fast moves times `MotorBackRatio = 80` %, 4800.
  Entry i is `top * (i/255) ** (100/180)`, entry 0 is 30 % of entry 1.
- A table entry is a step period in counter ticks. A tick is
  `PixelClock * 1000 / SystemClock` ns: 250 ns at start (48 MHz, pixel clock
  12), 400 ns once a scan is set up (40 MHz, 16). So the start-up table
  (60606..833) and the fast table of the scan (37878..520) are one physical
  ramp, 82 to 4800 half steps/s.
- The scan table is the same curve without the 80 %, cut off at
  `LPERIOD * ydpi / (MotorDPI << step select)` = 14000 * 3600 / 7200 = 7000
  ticks: from the third entry on every period is 2.8 ms. The pass is a
  constant 357 half steps/s, two half steps per line.
- The chip's own return of the holder after the pass takes the fast table:
  72438 half steps at 4800/s is 15.1 s, the 15.4 s measured. (That it is this
  table is read from the timing, not from the driver.)
- Motor current: reg 0x3b = ff (two bits each for move and scan among
  others); which end of the scale is more current is not known. The config
  of the 135i (`07b3:1436`) has the same curve with `MotorBackRatio = 50`.

Step select and motor current in the driver (`CGL126::STEPSEL`, `FSTPSEL`,
`VRSCAN`, `VRMOVE`; `CAsic::GetMotorTable`, `GetVref`, `SetSTEPNO`,
`Unit2Step`) **[mac]**:

- Reg 0xa0 bits 0-2 are the step select of the scan (STEPSEL), bits 3-5 that
  of fast moves (FSTPSEL). 0x09 is 1 and 1. The driver takes any value as a
  shift: the curve's top speed is `<< step select`, a distance is
  `units * (MotorDPI << step select) / UnitDpi` steps, the period of the scan
  table is `LPERIOD * ydpi / (MotorDPI << step select)`. For this model
  nothing but the start-up table sets the field (the only writer in the code
  is for a sheet feeder), so the vendor never runs it with another value and
  no recording can show one.
- With STEPSEL = 2 the driver's own arithmetic would give a scan table cut
  off at 3500 ticks (1.4 ms) and four steps per line: the same holder speed in
  steps half the size.
- The scanner does quarter steps. Trial of `optiscan/plustek/trials/steptest.py` on 2026-12-07
  (not a vendor move): from the state after the load, a feed move of 6.35 mm
  at the speed of the pass, then the second load move back to the home
  sensor. With 0xa0 = 09, 1800 half steps of 2.8 ms: 5.082 s, sensor back
  after 0.442 s. With 0xa0 = 11, 3600 steps of 1.4 ms: 5.061 s, sensor back
  after 0.444 s. Same distance, so a step was half the size. This is FSTPSEL
  on a feed move; STEPSEL in a scan has not been tried. **[hw]**
- For the pass of this model the step select enters the driver's arithmetic
  in two places only: the scan table (`GetMotorTable`, cut off in
  `SetSTEPNO`) and the step count of the ramp, which stays 3 (regs 0xa4/0xa5
  and 0xaa/0xab). Every other use is in the sheet-feeder code or converts a
  feed distance, and the pass has FEEDL = 1. `scan` (`optiscan/plustek/sequences/scan.py`; the
  vendor's pass with `--half-steps`) is the vendor's scan with 0xa0 = 0a and that table.
- Run on the scanner 2026-12-07 with the same strip as the half-step scan of
  that day: 36219 lines in 202.8 s, the holder back 15.4 s after the last
  data, both as with half steps, so the chip's own return does not run twice
  as far. The six windows of the holder start and end within 15 lines of the
  half-step scan (the first at lines 3528-8651 against 3527-8651, the last
  at 30387-35474 against 30392-35487) and are equally wide. **[hw]**
- Reg 0x3b bits 6-7 are the reference voltage of the scan (VRSCAN), bits 2-3
  that of fast moves (VRMOVE); 0xff is 3 and 3. `GetVref` masks them with the
  mode and enable bits of GPIO 11 and 12, so the value goes out on those two
  pins. The driver uses it only as a key for per-current curves in the config
  (this model has one curve for all). Which value is more current is still
  not known.

Step counts: `CAsic::MoveCarriage` takes a distance in 1/7200 inch, which with
half steps is the number of steps; 255 ramp steps at each end come off the
feed length written to the chip. 7200 (one inch) gives the 6690 of the
start-up move and the first load move, 72000 the 71490 of the second,
`LoaderEjectStep = 500` (thousandths of an inch, so 3600) the 3090 of the
eject and the quit. **[mac]**

Scan-type starts set SCAN in reg 0x01 before `0x0f = 01`, use FEEDL = 1, and
are followed by polls of 0x100 and bulk reads; they are not analysed here.

## A quieter motor on the scanner (2026-12-08)

The owner finds the hum of the pass the main nuisance of the scanner. Two
things were tried: a finer step and less motor current. **[hw]**

- Registers: reg 0xa0 bits 0-2 are the step select of the pass (STEPSEL),
  bits 3-5 that of fast moves (FSTPSEL); 1 is a half step (the vendor's only
  value), 2 a quarter, 3 an eighth. Reg 0x3b bits 6-7 are VRSCAN, bits 2-3
  VRMOVE (the motor reference voltage for the pass and for fast moves); the
  vendor writes 3 in both (reg 0x3b = ff).
- Short moves with `steptest` (`optiscan/plustek/trials/steptest.py`: 6.35 mm forward at the
  speed of the pass, then back to the home sensor; it uses the fast-move step
  select and so VRMOVE), each run twice, after `load`:
  - half: forward 5.082 s, home sensor back after 0.442 s.
  - quarter: forward 5.061 s, sensor back after 0.442-0.444 s.
  - eighth (reg 0xa0 = 19): forward 5.051 s, sensor back after 0.442-0.444 s.
  - quarter with current 2, 1, 0: forward 5.061 s, sensor back 0.442-0.444 s.
  - eighth with current 2, 1, 0 (run twice): forward 5.051 s, sensor back
    0.442-0.443 s.

  The same time home in every variant: the same distance, so the scanner does
  eighth steps and no steps were lost at any current value.
- To the owner's ear eighth steps were the quietest of the three step sizes;
  the current values made no audible difference at all, at quarter or at
  eighth steps. Whether VRMOVE reaches the motor driver on this board is not
  known. VRSCAN (`scan --motor-current N`, a flag removed since) was never run in a pass; the owner
  dropped the current as a lever.
- A whole pass in eighth steps (reg 0xa0 = 0b),
  `scan --sensor-speed 1 --eighth-steps` (the default since, without the flag), exposure 2, ran once, first try:
  `local/scans/20261208-wide-eighth`. 36219 lines in 405.6 s, holder back
  15.5 s after the last data (the same numbers as the quarter-step pass of
  the same morning, `local/scans/20261208-wide`); gain codes 28, 12, 22; six
  frames. Frame sizes (lines along x pixel pairs across), eighth: 5097x3492,
  5102x3488, 5095x3485, 5097x3483, 5095x3480, 5110x3484; quarter that
  morning: 5101x3491, 5093x3487, 5094x3484, 5103x3483, 5100x3480, 5115x3484.
  Lengths within 9 lines (the frame edges are found to a few lines), widths
  within one pixel. The pictures themselves were not looked at. The quit
  move after this pass was not sent: the owner had switched the scanner off
  before it (usb error "No such device"); the next cold start was normal.
- Step select 4 (reg 0xa0 = 21 in the short move, computed as 1/16 step: a
  table of half the eighth-step periods, 13890 feed steps) tried once: the
  motor hummed very loudly ("hellishly" in the owner's words), the home
  sensor bit never cleared (reg 0x101: d8, d9, f9, f8), the command stopped
  there and sent nothing more; state after: 0x02 = 18, 0x101 = f8, motor not
  running. So eighth steps are the finest this scanner does. One guess, not
  checked: the chip takes 4 as some coarser step and the motor stalls at many
  times the speed. Values 5-7 were not tried. A second try the same day, after
  a new load: the same loud hum and no movement to the owner's eye; reg 0x101
  went d8, d9, d1, d9, f9, f8, so the holder shook off the home sensor for a
  moment and came back onto it. The command stopped the same way.
- Between the two tries three loads in a row stopped after the forward move
  with the home sensor bit still set (reg 0x101: d9, f9, f8), the pattern of
  "Two loads that failed" (["Holder load"](session.md#holder-load)). The registers read after one of them were the
  vendor's (0xa0 = 09, 0x3b = ff), and `load` and `start` had not been
  changed. The fourth load went through with the holder pushed in smoothly
  to the stop and held there, so the cause was how the holder was pushed in,
  not the motor. Twice in the same stretch `start` stopped at "back to idle"
  with reg 0x32 = 9b for 9f: the holder had been set too shallow in the slot
  and the start-up move, which goes outwards, took it off the home sensor
  (0x101: d9, f9, f1, f0). With the holder 10-15 mm in the slot the start
  passed.
- Decision of the owner, 2026-12-08: eighth steps are the default of every
  pass (the whole pass and the passes frame by frame; `scan.DEFAULT_STEPS`);
  `scan --quarter-steps` (removed on 2026-12-22) gives the former default for the whole pass,
  `--half-steps` the vendor's. Not run in eighth steps: any pass frame by
  frame (`scan --plan`), a pass at 7200 lines per inch, passes backwards, a
  pass at sensor speed 2. The fast moves (start, load, quit, the move to a
  frame, the chip's return) are still the vendor's half steps.

## Faster idle moves: the trial (written and run 2026-12-10)

Every fast move runs the vendor's curve at `MotorBackRatio = 80` %: 2400 full steps a second, 17 mm/s. In a scan
frame by frame the moves to the frames and the returns take about 1.5 of 12 minutes, with three passes a frame
more than 4. `movetest --speed PERCENT` (`optiscan/plustek/trials/movetest.py`), after `load` with the lamp off: the first load
move again with the table of the curve at PERCENT of its top (the whole curve scaled: the ramp as many steps,
steeper), then the second load move unchanged. `sensor back after` of the second move tells how far the first
went: sooner than at 80 means steps lost. Planned forward times in eighth steps: 1.64 s at 80, 1.31 at 100, 1.05
at 125, 0.87 at 150, 0.65 at 200, 0.52 at 250. To run: 80 first for the figure to compare with, then upwards,
stopping at the first run that comes short or hums; the speed to use lies well below that. Nothing else uses
another speed yet.

**On the scanner, 2026-12-10** (empty holder, eighth steps, `movetest` after `load`; the way back at the usual
speed, its time until the home sensor bit returns says how far the move forward went): **[hw]**

| top speed, % of the curve | forward, s (planned) | sensor back after, s |
|---|---|---|
| 80 (the vendor's) | 1.648 (1.639) | 1.563, 1.562, 1.564, 1.561 |
| 100 | 1.316 (1.308) | 1.561, 1.562 |
| 110 | 1.197 (1.190) | 1.565 |
| 115 | 1.149 (1.135) | 1.562, 1.564 |
| 120 | 1.094 (1.088) | 1.563 |
| 125 | 1.054 (1.048) | 0.699: steps lost |

The motor follows the curve up to 120 % and loses steps at 125 % (the holder went less than half the way; the
whole ramp is scaled with the top, so this is the limit of that steeper ramp too, not of the top speed alone).
150 and 200 % were not run. After the trial the commands and the editor make every fast move in eighth steps at
100 % (`moves.percent`, `moves.FAST_PERCENT`; the global `--vendor-speed-moves` gives 80 %, and half-step moves stay the
vendor's recorded tables). Written 2026-12-10, not run on the scanner: only the load's move forward has run above
80 %, the moves backwards, the long move to a frame and the chip's return after a pass have not. The Mac app did
not set the speed and made its moves at 80 % until 2026-12-11; since then it makes them at 100 % too.

Two things the first runs showed. The way back from the trial is 1.56 s, not the load's 1.0 s (the trial starts at
the home sensor, further in), so the trial has its own limits. And the first table upload of a second trial in a
row answered 0a to the read of wValue 0x8E, wIndex 0x0018: the vendor's `CIOUSB::EndWriteTransaction` (ScanApi
0xc38c0) reads that byte again while bit 2 or 3 is set, at most 256 times, and so does `Sequence.upload` now; with
that, nine trials ran in a row. The recordings have 02 at the first read every time.

**A whole step (2026-12-10, at the owner's wish, for more torque).** `steptest full` (removed on 2026-12-22): step select 0 of the fast moves
(reg 0xa0 = 01), never written by the vendor: 900 steps (390 in the feed length) at 5.6 ms, the same 6.35 mm in the
same time as the other step sizes. Run once after `load`, right after a run in half steps: forward 5.081 s (half:
5.082), the home sensor back after 0.330 s (half: 0.351 s; the way back at 100 % of the curve in eighth steps). So
the chip takes 0 as a whole step and the holder goes about as far (6 % less time back; one run each, not looked
into). To the owner's ear the motor crunches badly in whole steps. Not used for any move; a fast move in whole steps
(at the top of the curve) has not been run. **[hw]**

## Every move in eighth steps (2026-12-08)

At the owner's wish every fast holder move is in eighth steps too
(`optiscan/plustek/chip/moves.py`; `--half-step-moves` before a command gives the vendor's):
the start-up move, both load moves, the move on quit, the move to a frame and
the chip's own return after a pass. Not the vendor's settings, its arithmetic
**[mac]**, run on the scanner **[hw]**.

- Reg 0xa0 bits 3-5 (FSTPSEL) = 3: 0x19 between passes, 0x1b in a pass in
  eighth steps. It is written before every move; the scan set-up writes 09.
- Step counts and the curve's top speed are shifted by the step select
  (`CAsic::Unit2Step`, `GetMotorTable`): 19200 eighth steps/s, the same
  holder speed.
- The ramp. With the vendor's table of 256 periods the ramp would be 255
  eighth steps, a quarter of the distance and four times the acceleration.
  The driver takes the table length from the config's `MotorSteps`
  (`CAsic::GetMotorStep`; 512 and 1024 in other models' files, absent here,
  so 256) and `MoveCarriage` writes FMOVNO (reg 0xae/0xaf) = min(steps / 2,
  length - 1) and FEEDL = steps - 2 x FMOVNO. So: a table of 1024 periods of
  the same curve (2048 bytes to each of the two addresses), reg 0xae/0xaf =
  03 ff, and the feed lengths 26754 (start-up and load forward, 6690 in half
  steps), 285954 (load back, 71490) and 12354 (quit, 3090). The ramp then
  lasts 0.124 s against the vendor's 0.127. The pass registers get
  0xae/0xaf = 03 ff too, for the chip's return.
- On the scanner, each with the first try of the move: start-up move 1.648 s
  twice (vendor 1.667); load forward 1.648 s, back 1.014 s, sensor back after
  0.984 s (reg 0x101 d9, d1, f1, f0, d1, d9, d8); `prescan` (the pass itself
  in half steps, the return in eighth steps); `scan --after-pass --plan`, six
  frames at exposure 3 in eighth steps: moves to the frames 1.5, 3.8, 6.0,
  8.2, 10.5, 12.7 s, passes 92.6-93.1 s, the holder back 4.0 to 15.2 s after
  the last data, all as in half steps; quit move 0.899 s (vendor 0.92). So
  the chip takes a table of 1024 steps and FMOVNO above 255.
  `local/scans/20261208-eighth-prescan`, `local/scans/20261208-eighth-frames`
  (pictures not looked at).
- One load before these failed as the three of the same day did (reg 0x101
  d9, f9, f8); the next, with the holder pushed in smoothly, passed.
- Not run this way: a whole pass at 3600 or 7200 with its return, the load
  with the lamp on, the passes backwards, `steptest`. (Since then: the whole
  pass at 3600 the same day (["The modes against each other"](pictures.md#the-modes-against-each-other-and-against-the-vendor-program-2026-12-08)) and at 7200 on
  2026-12-11 (["Both rows by default"](sensor-rows.md#both-rows-by-default-the-normal-scan-and-ultra-resolution-2026-12-11)), passes backwards on 2026-12-12
  (["The runs on the scanner"](strip.md#the-runs-on-the-scanner-2026-12-12-and-the-editor)).)

## The long way home in eighth steps on a 135i (2026-12-25)

One owner's 135i, Scanner Tester 0.11.0: ways home longer than 11 s after a pass, by the step select of the fast moves. **[hw]**

| Unit | eighth steps | half steps |
|---|---|---|
| this one, our driver | 1 home, 4 not | 13 home |
| this one, QuickScan Plus | none made | 6 home |
| another owner's, our driver | 9 home | 21 home |

In three of the four the motor bits of reg 0x100 stayed set until our stop at 25 s, and the owner heard a high whine for about 15 s
with the holder standing; the log of the fourth ends 11.7 s into the way home, the scanner gone from the bus. The holder stood three
to nine inches of `out` from the slot, a different place each time. Ways home of 1.7 to 6.3 s in eighth steps all went through. Both
tables reach the same speed (about 1250 full steps a second) in the same 0.24 s, so the step itself is what differs. That the motor
has less torque to spare in finer steps is an inference; no register shows a stall. The editor makes its fast moves in half steps
since (`moves.chosen`).

## Motor stop (tested 2026-12-07)

`tools/trials/stop_test.py`: cold start with a holder, and 0.5 s into the start-up
move the stop this project had taken from SANE's genesys backend: `0f = 00`,
then `02 = 48`. **[hw]**

Reg 0x101 after the stop: d9 for another 1.02 s, f9 (the move ended at its
usual 1.52 s + 0.14 s), then **d9 again** from +1.16 s to +2.69 s, f9, f8 at
+2.83 s. So the move was not cut short, and a second move of the same length
followed it. After: 0x01 = 22, 0x02 = 48, 0x09 = 08, 0x0f = 00, 0x101 = f8,
motor bit clear.

The owner heard a short move and then silence. **[hw]** So the motor stopped
at the stop: `02 = 48` takes motor power away. The status bits went on counting
a move the motor no longer made, and then counted a second one, which the motor
did not make either. MOTORENB and FEEDFSH in reg 0x101 show the step counter,
not the motor: after motor power is cut they say nothing about motion. The
holder is therefore about 0.5 s of the start-up move from where it started,
not two moves. What makes the counter run a second time (most likely
`0f = 00`) is not known.

How the vendor driver ends a move early (`CAsic::MoveWithDetectSensor`,
disassembled): on its event it clears only the motor power bit of reg 0x02
(`_MTRPWR(0)`), writes feed length 1 (`_FEEDL(1)`), then waits up to 1.5 s for
the motor bit (`WaitMotorStop(1500)`). It does not write reg 0x0F. None of the
recordings has a write of `0f = 00`. **[mac]** The config's `RegStop = 0x3a,0`
is used by the scan stop and status functions, not by this.

`optiscan/plustek/chip/sequence.py` now stops that way (reg 0x02 read, written back without
bit 4; FEEDL = 1). Tested the same way on 2026-12-07, 0.5 s into the start-up
move: reg 0x101 read f9 (feed finished) 1 ms after the stop and f8 (motor bit
clear) after 0.14 s, steady for 3 s, no second count. After: 0x02 = 08,
0x09 = 08, 0x101 = f8. The owner heard a short move and then silence. **[hw]**
