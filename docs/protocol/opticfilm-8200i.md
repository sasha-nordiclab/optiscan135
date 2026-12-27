# The OpticFilm 8200i and 8300i

The scanners whose holder is pushed by hand, a frame at a time.

Part of the [protocol notes](../protocol.md); the marks in square brackets that say where a statement comes from
are explained there.

## The OpticFilm 8200i Ai

`07b3:1825`, version 0702. Read from one owner's recordings of VueScan 9.8.60 on Windows and on a Mac (issue 15,
2026-12-20; Scanner Tester 0.6.1; `recordings/8200i-banenaa`). `optiscan/plustek/model8200i/driver8200i.py` is the driver, run by the owners
of two units (below); `optiscan/plustek/model8200i/of8200i.py` holds the Windows program's scan as functions of the measured values;
`tests/models/test_of8200i.py` rebuilds all 21 whole scans of the Windows recordings from it, transfer for transfer (600 to
7200 dpi, infrared, two exposures, a crop), and the end of the cancelled one.

**The same as the 135**: the requests, the register names, status in 0x101, the front end through 0x51/0x5d/0x5e, the
shading table at 0x10014000, the motor tables and their formula, the buffer layout (16 banks), the order of the
calibration.

**Different**: the holder is pushed by hand and a carriage moves. The 135's start, load, eject and quit must not be sent.

- **Home**: reg 0x101 bit 3 is set while the carriage is at home (the 135: a holder at the sensor). The program on
  Windows calibrates with the carriage there up to the dark lines; the 128 white lines are taken while it sets off
  (reg 0x02 = 10), and bit 3 goes out. The Mac program first moves 1358 steps out.
- **Moves** (14400 steps an inch). Towards the reference: reg 0x02 = 18, 28292 steps asked for, 0xaf = 7f; about 1 s
  later endpoint 0x83 gives `04` and the program writes 0x02 = 08 and a feed of 1. Then the feed to the window (13124
  the preview, 13524 the owner's frame), then the pass with 0x02 = 30, after which the chip brings the carriage back
  and `04` comes again about 2 s later. The buttons give `40` and `08` on the same endpoint.
- **A line** is (last - first) x dpi / 7200 pixels, RGB 16 bit; reg 0x2c-0x2d = dpi / 6. `MAXWD` = 10851 + pixels / 4,
  from 3600 dpi pixels / 2. The scan period is 14000 x exposure x dpi / 14400 steps' ticks; at 7200 a line takes two
  line periods (reg 0x1d = 81).
- **Calibration**: black from pixels 20 to 51 of the short lines, zeroed as on the 135; gain codes for a white line of
  0xe000; black raised by 0x500 for the dark lines and 0x100 more for the white ones; levels with 16 dropped at each end;
  unity gain in the table 0x2000; white to 1.02, 1.01, 1.02 of full scale, infrared to 0x13000. All gain codes, offsets
  and table gains of the colour scans come out of the recorded data exactly. Not worked out: how VueScan smooths the dark
  levels along the line and the exact factors by which the colour gains are
  raised for the pass (bounded to within 2 %).
- **Infrared**: a second whole scan of the same window, the lamp off (0x03 = 20) and reg 0x37 bit 2 set; black stays at
  zero for the dark lines and goes up by 0x800 for the white ones and the pass.
- **Cancel**: the read under way ends, request 0x8d, then the ending of a whole pass.
- **The Mac program** sends another sensor timing (0x06 = 10, 0x52-0x57, 0x5a, 0x5b, 0x70-0x73), four times the line
  count in 0x25-0x27 and reads two rows a line: 6866 rows of 4980 pixels at 3600 in 28.8 s, against 3439 in 19.3 s.
  Its second exposure is 56000, the Windows one's 28000.

**The driver** (`optiscan/plustek/model8200i/driver8200i.py`, written 2026-12-20; every step has since run on owners' scanners, below) sends those lists, works the
calibration out on the way and starts only from a scanner at rest at home. Its limits: the reference has to report
between 0.6 and 1.6 s (recorded: 0.93 to 1.00), a feed may take half as long again as recorded, the way home 8 s. A pass
that goes wrong ends as the cancelled one and the chip brings the carriage home; any other move is stopped with the
program's own motor stop, and the carriage then stands away from home. From there either the scanner is switched off and on, or
the step `8200i-home` brings it back ("The way home" below). Since 2026-12-22 (made-up scanner only): a clear home bit (reg 0x101
bit 08) reads as "away" whatever the other registers say; Ctrl-C or one read that fails while the chip brings the carriage home is
waited out, and only a carriage that does not come within the limit has its motor stopped; a scan that stops puts the infrared
light out (reg 0x37 bit 2); a scanner whose lamp another program left on is started again before a scan. On the made-up scanner of `tests/models/test_driver8200i.py`, given
the lines of a recorded colour and a recorded infrared scan, it sends what the program sent, but for the smoothed dark
levels. The scanner tester offers it to an owner on a Mac, a command at a time. Its windows are the recorded ones at 600, 1200, 1800,
2400, 3600 and 7200 (6881 lines of the owner's frame); `exposure=2` doubles
the line period on the calibration of a single exposure, as VueScan's multi-exposure pass (colour only). 1800 (a feed of 13528,
1720 lines) and 2400 (13524, 2293 lines) are from `171525-ladder`, added 2026-12-22 and not run by us (1800 ran that day:
"Run by our driver on the Ai" below); the editor takes 1800 and
not 2400, whose lines it cannot bring to the 3600 across of a stored pass by a whole number of pixels.

**The owner's second answer** (2026-12-20, Scanner Tester 0.7.0 on a Mac; `local/owners/8200i-banenaa/own-driver`, `mac2`;
the logs may be kept in the repository, without pictures):

- Just switched on: reg 0x101 = 4c, 0x01 = 00, 0x03 = 8f, 0x0b = 21, 0x32 = df, 0x37 = 30. Our start took it to d8.
- Our first part of a scan read the dark lines whole, and the one step before them took the carriage off the home
  sensor (0x101 = f4). So it does in 2 of the 22 recorded starts of VueScan under Windows, which then scan as usual.
- VueScan ended by force 15 s into a pass at 3600 (2612 rows read): the motor ran on for 2 to 3 s, the carriage stayed
  away, the light stayed on. Switching off and on brought the carriage home (0x101 = 4c, then d8 from VueScan's own
  start; only reg 0x37 read 70 for 30), and VueScan then started as ever. The way back without switching off is on a recording of the
  next day ("VueScan started again" below).
- With no holder, at Crop size Maximum (pixels 242 to 10610 at 7200, 2418 rows at 1200): every value is 65535. The light
  reaches the whole window and no edge shows, but its evenness cannot be read: white is set to 1.02 of full scale.

**A second unit** (issue 16, AlLaguna, 2026-12-20): an 8200i SE, the same id and version, on Windows with WinUSB, the
driver at 04dd1ff run a step at a time. The dark step left it away as on the Ai; after a power cycle 600, 1200, a cancel
at 3600, 3600, infrared, 7200 (his own window, 6878 lines) and two exposures all ran to the end, the reference at
0.86-0.875 s. The colour rows lie 24 x dpi / 7200 lines apart (red ahead, blue behind green); the infrared pass 1 line and
2 px off the colour pass. Left by another program it reads "ready" (0x101 = ec, the lamp on), as after our own start
("A scanner already started" below). The logs: `recordings/8200i-allaguna`.

**The first unit, every step** (2026-12-21, Scanner Tester 0.7.2 on a Mac; `recordings/8200i-banenaa/driver-20261221`): start,
600, 1200, 3600, infrared at 3600, two stops at 859 lines and one at 456 lines by the person's Stop: all ended with the
carriage at home (0x101 = f8, e8 after a stop), none "away". **[hw]** Both units' logs, read together:

- The writes are the same on both but for the front-end codes and reg 0x37, which is written back as read (bit 6 read
  set three times on the SE, never on the Ai). No register pins as between the 135i's.
- Gain codes at 3600: SE 29, 17, 26; Ai 25, 14, 21. Zeroed offsets: SE +3, +7, +3; Ai -21, -21, -23 (VueScan's on that
  Ai are close to these).
- The reference reports after 0.86-0.875 s on the SE and 0.94-1.00 s on the Ai; the feed to the window takes 1.17-1.24 s,
  the way home 2.6-2.7 s after a whole pass and 1.8 s after a stop: inside the driver's limits. A `04` of the pass before
  waits at the start of the next scan and is read away before the reference is waited for.
- The one step before the dark lines took the carriage off the home sensor in 15 of 16 scans. So nothing ends on purpose in
  the calibration: a Stop asked for there is taken up in the pass, from where the chip brings the carriage home.
- `exposure=2` on main sends what the SE was sent. The 7200 window on main has 6881 lines (VueScan's); the SE ran 6878, so
  ours of 6881 has not run on a scanner. (One was stopped by hand at line 4075 on 2026-12-22; none has run whole.)
- Infrared: 0.2 to 0.9 % of the values are at full scale, inside the picture; VueScan's own infrared pass on the same strip has as many
  (0.22, 0.94, 0.77 %). It follows from the white level of 0x13000, above full scale.

**VueScan started again after it was ended in a pass**, the scanner not switched off (`recordings/8200i-banenaa/vuescan-cut-20261221`,
one recording). It reads reg 0x03 (20; 00 after switching on), writes its start-up registers twice as after switching on
(reg 0x01 = 22, 0x02 = 78), then only reads reg 0x101: f1 for 6.0 s, f9 for 0.1 s, f8. No motor start (0x0f = 01) is sent, so the
chip brings the carriage home by itself; whether the motor already ran before the writes was not read. The log ends right after. It is
one recording, from one place of the carriage, with the table of the Mac program, which differs from ours.

**The way home** (`of8200i.way_home`, the step `8200i-home`; written 2026-12-22 from that recording, run on no scanner).
`usb-20261220-161058-plain.log`, 3.476 to 3.643 s, 25 transfers: reg 0x0e = 00, the start-up table with reg 0x36 = 04, request 0x8c
with 0e twice, 0x0b = 84, 0x13 = 0f, 0x0b = 8c, 0.1 s, 0x0a = 40, the eight writes of the front end, 0.05 s, the table and 0x8c
once more. Reg 0x101 read f1 at 3.644 s, f9 at 9.659 s, f8 at 9.765 s. Ours leaves out the two blocks of 34 bytes that VueScan writes
to the scanner's memory before it (0x000fff00, 0x000fff01), which our start does without. It is sent from "away" and "moving", not
while the chip still scans (reg 0x100 bit 0: VueScan did not read it there), and waits 10 s for home. No scan is
recorded after it: a trial has to make one at once. Since then it has run on the Ai (2026-12-22, from beside the home sensor
only), a whole infrared pass after it: "Run by our driver on the Ai" below.

**A scanner already started** (the step `8200i-restart`, written 2026-12-22, run on no scanner). VueScan sends its start-up block at
every opening: all 11 Windows logs of 2026-12-20 begin with it, sent to a scanner at home with its motor off. So a scanner that
another program, or an earlier run of ours, left started gets the block again before the first scan. A build without that
step asks for the switch, as before. Since then it has run on the Ai (2026-12-22): "Run by our driver on the Ai" below.

**The buttons** (`171752-buttons`): IntelliScan gives 40 (15.470 s), QuickScan 08 (22.330 s). In the editor they scan the frame and
make the preview.

**Exposure by the frame** (2026-12-21, worked out on banenaa's recorded passes of one frame; not run on a scanner). The
shading table brings open light to 1.02 of full scale at exposure 1 and stays so for a longer one, so a sample grows with
the exposure and the scale of the file ends first: before the converter's (1.07 times open light) and before the well a
135's pixel has (`meter.WELL`; an 8200i's is not measured). Since then passes at 1.7, 3.7 and 6.8 have run on the Ai at 3600
(2026-12-22, "Run by our driver on the Ai" below).

- The preview at 600 gives the thinnest place of the same frame at 1200 (exposure 1) as 32479, 15208, 8692 against
  32626, 15257, 8732: within 1 %. At 0.9 of full scale the film took exposure 1.8 in red, 3.9 in green, 7 in blue.
- Exposure 2 against 1 at 1200 (`171403-exposure`): about 400 counts do not grow with the exposure (`editor8200i.BLACK`); above
  them 2.00 times in the dense places and 2.06 at 25000 counts. Red ran full in 0.9 % of the picture at 2. `editor8200i.scaled`
  brings a pass back to exposure 1 with light x (1 + 0.07 x light / 65535) above the black (`GROWS`, 2026-12-22): within 1.5 % of the
  pass at 1 from 2000 counts up, where a straight line was up to 4.8 % off. The calibration's own black (what it adds for the
  white lines times the mean gain of the shading table) is 340, 310, 305 and fits the two passes worse, blue most.
- The two joined by `optiscan/picture/merge.py` lie 0 to 0.2 lines and no pixel apart; noise with the grain in it in the dense places
  0.97, 0.88, 0.91 of the pass at 1 alone.

`editor8200i.advise` gives the exposures, `Station._hand_passes` makes the passes: Auto takes the preview's, or makes a
quick pass at 600 first, and checks it on the first pass (the holder may have been pushed on); OptiScan passes the frame
again at the limits of green and blue, up to 3600 dpi. The line period is `LINE_PERIOD` x the exposure in steps of 16
ticks, up to 8, at 7200 up to 4.6 (a step of the carriage has to fit 16 bits of a motor table). Every frame is stored on
the scale of exposure 1, so that a film scanned at several exposures has one film base.

**Infrared at a lower resolution** (2026-12-21, the same owner's frame; a question of time). The editor makes the infrared
pass at 1200 dpi whatever the frame's resolution (`editor8200i.INFRARED_DPI`), and `infrared_layer` lays it on the finer
colour pass. A scan takes 14 s at 1200, 28 to 29 s at 3600 and 88 s at 7200, of which 8 to 9 s are the calibration and the way. No
infrared pass at 1200 is recorded (600 and 3600 are) and none has run on a scanner (nine have on the Ai since, 2026-12-22: "Run by
our driver on the Ai" below). The window and the steps are the
colour pass's at 1200, which has run on two scanners. Tried on the recorded infrared pass at 3600 averaged down by three:

- A speck of some 13 pixels at 3600 (90 um) that takes 5 to 9 % of the infrared is paler at 1200. With the levels made for
  3600 (0.93, 0.97) the pass at 1200 loses 40 of 96 places. With `LOW_LEVELS` (0.95, 0.98) it finds 93 of them and 35
  more. All 35 are specks: in the infrared at 3600 their mean over 3 x 3 pixels is 0.938 to 0.951, and no one of 400 places
  of clean film goes under 0.97.
- Against the pass at 3600 read with (0.95, 0.98) too, as the editor reads a frame (213 places): the pass at 3600 with its
  own levels finds 82, the pass at 1200 with `LOW_LEVELS` 116, 115 of them real. What stays out is fainter than that.
- A frame scanned at 1200, its infrared at 1200: 148 places with `LOW_LEVELS`, all real, 69 with the others.

- The repair of the Dust tab on a piece of 1024 x 1024 pixels of the same frame: of 20 places 9 stood out of the picture;
  3 are left with the marks of the pass at 3600, 1 with those of the pass at 1200.

The levels are chosen by "infrared_dpi" of the frame in scan.json; frames scanned before have none and keep theirs.

**Infrared after the preview** (2026-12-21, at the author's word; on the simulated scanner and recorded passes only). Preview is
the colour pass at 600 and then the infrared pass at 1200, about 11 and 14 s; the scan of the frame uses that infrared
pass and makes none of its own. The preview is stored first, so the page shows it while the infrared runs, and a Stop there
keeps it. Whether the holder stands where it stood is told by the pictures (`editor8200i.stands`): the preview and the first pass of the
scan at 300 dpi are alike by 0.94 to 0.95 at the place the windows give on 20 pairs of recorded passes, by 0.80 or less a pixel (85 um)
aside; the best place may be the next pixel if the place itself is within a tenth as good. Moved by 2 lines of 1200 the holder counts as
standing (`infrared_layer` finds that much), by 4 it does not. If it was moved, the infrared pass is made anew after the colour. All those pairs are of one owner's frame.

Not done: the infrared pass on the way back of the preview's carriage. No recording of an 8200i has a backward pass: after every pass
the chip takes the carriage home by itself (reg 0x02 = 30). The 135 passes backward with reg 0x02 = 34 or 14, on a chip of the same
family, but the white lines of both lights are taken at the reference before the carriage leaves it, so the front end, the shading
table, the lamp and the resolution would have to change with the carriage away from home. That needs a trial on an owner's scanner.

**The columns at 7200 dpi** (2026-12-22, read in the first owner's recorded pass, `171035-top`, 6881 x 9960). The even
sensor columns (counted at 7200 from pixel 0; the window begins at 410) see a place of the film 4 lines later than the odd
ones: at twelve places in all three colours even against odd columns fit best at 4 lines, correlation 0.58 to 0.88,
against -0.08 to 0.13 with no shift. At 3600 and 1200 they lie on the same lines (0.74 to 0.93 with no shift). It is the distance
the 135 has between its two rows (`wide.row_distance`). Until that day a frame at 7200 was stored with the shift in it. An
8300i is taken to have the same (3.95 lines by pyopticfilm's notes; no log has its pass at 7200).

**Run by our driver on the Ai** (2026-12-22, issue 15, Scanner Tester 0.10.0 and `trial-3`): `8200i-restart` (16 ms, nothing moves);
`8200i-home` in 0.3 s from beside the home sensor (`0x101` d0, d9, d8; not from farther away) and a whole infrared pass after it;
1800 (1720 lines), exposure 2 (levels 2.0 times those of 1), infrared at 1200 (nine passes whole), the editor from Connect to Export
with passes at exposure 1.7, 3.7 and 6.8 at 3600. A line took 9.52, 20.73 and 38.09 ms, as reckoned. A pass at 7200 and exposure 1.7 was
stopped by hand at line 4075 of 6881 and ended clean. The start sent to a cold and to a started scanner is the same to the byte.

**Which way round.** A pass laid as the scanner gives it shows a film that lies emulsion down as its mirror image (the owner's film with
writing on its edge), and one that lies emulsion up the right way: the reverse of the 135. The editor turned it over for the wrong side
until that day. Told by one owner; the 8300i is taken to do the same.

**The sound of the slow passes.** The owner heard the motor loud at exposure 3.7 and 6.8. The pass makes 14400 steps an inch, quarter
steps (reg 0xa0 = 12: bits 0-2 for the pass, 3-5 for the fast moves), 714 a second at 3600 and exposure 1, 420 at 1.7, 193 at 3.7
and 105 at 6.8, and as few at 7200 and 1.7. VueScan's recordings go no lower than exposure 2. Eighth steps made the slow passes of the
135 quiet (reg 0xa0 there). `of8200i.image_pass(fine=True)` writes 0xa0 = 13 before the pass, with a table of half the periods, so the
carriage goes as fast; the next scan writes 12 again. It has the step `8200i-fine`, is in the Scanner Tester only and has **not run on
a scanner**. That the sound does no harm is not proved either.

**Asleep.** After two to five minutes without use the light turns orange and the scanner leaves the USB: a command then ends in
"Other error", a Connect finds no scanner. A button on it wakes it (the owner's words; no log holds the moment).

**Missing.** On a real 8200i have not run: a whole pass at 7200 on the Ai (6878 lines on the SE), 2400, the way home from farther than
beside the sensor, eighth steps. Unknown: the travel outside the recorded windows, and how full the pixel's well is.

## The OpticFilm 8300i

`07b3:181f`, bcdDevice 0702, firmware string 20241113. Read from the logs of one owner's 8300i SE (issue 2, 2026-12-20; attached there, not in the repository, here in
`local/owners/8300i-frivility`), worked through on 2026-12-21 and 2026-12-22. They are of pyopticfilm driving the scanner, not
of the vendor's program: what the chip answers is certain, which of the writes it needs is not. pyopticfilm is under the GPL:
its logs and notes were read for facts, nothing of its code is in ours. The driver is the 8200i's (`optiscan/plustek/model8200i/driver8200i.py`) on
another profile (`of8200i.OF8300I`, steps `8300i-start`, `8300i-scan`, `8300i-infrared`; written 2026-12-22). It ran on a real one on
2026-12-26: "Run by our driver" below.

**The same as the 8200i**: the requests and register names, the start registers, the buffer layout, the front end,
`MAXWD` (10851 + pixels / 4, from 3600 dpi pixels / 2), the window 242 to 10610, the shading table (0x10014000, unity 0x2000,
21064 bytes announced at 1200, 63192 at 3600), the order of the calibration, the end of a pass, infrared as a second whole
scan with the lamp off (0x03 = 20) and reg 0x37 bit 2 set. With the values below our lists give the registers of every recorded
motor start.

**Different**:

- **The requests**: 04 for the registers, 0c for 0x8c and for the byte of the interrupt; reads of index 0x18, of the gpio and request
  0x8d are in none of the logs. Our driver makes the first two, writes the answers into its log and refuses nothing by them. Index
  0x18 reads 02 before the first scan and 12 after it, the gpio 00 and 01 (2026-12-26).
- **The clock and the line**: a tick is 250 ns (3625 lines of 15000 ticks in 13.6 s, of 60000 in 54.4 s), the line period
  15000 ticks in steps of 8. Request 0x8c is 0e at the start and before a scan, then 0d; reg 0x0b is 84 and 8c in the
  start and 6c in a scan (the 8200i: 44 and 4c).
- **The sensor's timing**: 0x06 = 10; 0x52-0x57 = 08 0a 00 02 04 06; 0x5a, 0x5b = 22 4a; 0x70-0x73 = 06 07 07 08.
- **The motor curves**, in the terms of `motor_tables.curve_table`: the scan (10, 10000, 240) and the way to the reference
  (60, 2400, 360) at 250 ns, the feed (10, 6000, 240) at 500 ns. All seven tables of the logs come out entry for entry.
- **The feed to the window** is 13128 - 2 ((steps - 1) // 2), steps being the ramp of the scan table: 13112 at 1200, 13126 at
  3600, 13128 at exposure 4 at both (`08-1200-long` 13.47 s, `10-3600-infrared-long` 48.19 s), so 13040 at 600.
  Reg 0x33 is 1f on both feeds and the pass (0xaf = 7f or ff there), 04 on still and white lines (0xaf = 46).
- **The whole start-up block goes before every scan**, not only after switching on: `02-warm-up` 0.023 to 0.044 s,
  `07-1200-infrared` 9.674 s, `10-3600-infrared-long` 18.8 and 42.4 s. Two logs (`04`, `07`) begin on a scanner started before.
- **The white lines** have reg 0x02 = 30: the carriage goes home after them (0.17 to 0.23 s) before the table is sent.
- **The byte 04 of the reference** is read by a control read (request 0c, value 0x8e, index 0x21) that keeps one 04 and gives it
  once: 04 at 12.906 s of `07-1200-infrared`, 00 at 12.908 s. The one a way home left there is read away before the next way to the
  reference.
- **A line at 3600** over the full window is 31104 bytes and takes one line period (reg 0x1d = 80).
- **Times**: `04` 1.045 to 1.081 s after the start of the way to the reference, the feed 1.19 to 1.24 s, home 2.6 to 2.8 s
  after the last line; about 0.5 s between the lamp switched on or off and the lines read.
- **Reading**: a pass was read by requests of whole lines, 51840 bytes at 1200 and 31104 at 3600. Ours asks for as many whole lines
  as go into 61440 bytes; a line at 7200 is 62208 and is asked for alone, which is on no log.

**The picture**: 16 bit RGB, mirrored across; the red row 12 lines ahead of green and blue 12 behind at 3600, 4 at 1200; no
shift between even and odd columns at 3600. By our arithmetic the recorded calibration lines give the gains that were used within two
codes, and `editor8200i.advise` gives exposures of 1.5, 3.2, 5.4 on the recorded film. A pass of 60000 ticks reads 4.09 to 4.18
times one of 15000, which the 8200i's curve gives too. The window shows the holder around the frame: that owner's opens at
pixels 258 to 10360 and lines 192 to 7066 of a pass at 7200, another's at 211 to 10210 and 130 to 7012, so the editor looks for the
edges in each frame (`editor8200i._opening`). At the rim the holder lets through up to 2 % of the frame's light (4.5 % in infrared); the first
holder has a glint on its left edge, up to 17 %, and leaves the window open to its rim on the right. A pass has 604, 1209, 3625 and 7253 lines
at 600, 1200, 3600 and 7200 and takes 4.5, 13.6 and 54.4 s from 1200 up at exposure 1. The longest exposure is 8, at 7200 4.3 (a
step of the carriage has to fit 16 bits).

**The buttons** give 40 and 08, as an 8200i's (`03-buttons`, 11.2 and 13.1 s).

**A hang**: a short still line after still lines of 60000 ticks, with nothing set up in between, left reg 0x101 at c9 until the
scanner was switched off (`12-standing`, 14.36 s). The same line right after the whole register table and the motor tables were sent worked
every time. So the set-up goes at the head of every scan.

**Run by our driver** (2026-12-26, Scanner Tester 0.11.0, an owner's 8300i SE, by the gains and the holder probably another than that of the logs; firmware the same). All of it
without a USB error and without a hang:

| Step | Took | |
|---|---|---|
| Start | 0.07 s | from reg 0x101 = 4c to d8; nothing moves |
| 1200 | 13.0 s | the pass 4.51 s, home 2.68 s after its last line |
| A stop at a quarter of the pass | 8.7 s | home in 1.78 s, reg 0x101 81, a1, a9, e8; e8 stays, with 10 clear, and the next scan takes it |
| Exposure 2, then 1200 | 17.6 s, 13.0 s | the pass 9.03 s; no hang after it |
| Infrared at 1200 | 13.0 s | lies on the colour within a line; the three rows read alike (51400 to 51900 through clear film) |
| 3600 | 23.2 s | 3625 lines in 13.59 s |

Gains 46, 39, 43 and in infrared 24, 33, 29. The first scan after switching on lay 0.7 to 0.9 of a line (1200 dpi) after all the later ones,
which lie on each other within 0.02 and differ by 0.4 % in level; the logs' first scan was off by a line too. The colour rows lie on each
other within 0.05 with 4 lines at 1200. **The level that does not grow with the exposure** is about 250, against 400 on an 8200i: with it the pass
at 2 brought to 1 is within 1.4 % of the pass at 1 in green and blue from the densest film on (`Profile.black`; the red had no dense film).

**Not tried**: 600 and 7200 dpi (their values follow from the formulas, checked against pyopticfilm's lists); exposures other than 1 and 2 (4 is in
pyopticfilm's logs). `scan --dpi 600` is refused on an 8300i;
the way home of a carriage left away, for which the driver asks for the switch. The editor's Preview is made of a pass at 1200
(`Profile.preview_dpi`), so it needs no 600.
