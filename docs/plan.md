# Plan

What comes next, in the order the author gave on 2026-12-12. Each item says what "done" is. Facts about the scanner
go to `docs/protocol.md` once they are measured; this file only lists the work.

## 1. Try on the scanner what was written without it

Everything here was written and tested on the model scanner or in the simulation only. Each trial needs the author's
agreement at the scanner, as every scanner command does.

- **OptiScan there and back** (`framescan.from_where`; the history in "There and back in the editor", `docs/protocol.md`).
  First trial: one frame with two passes at 3600. Done when: the backward pass gives data, the holder ends at the
  home sensor (reg 0x101 = f8), the join uses the backward pass, and edges show no comb of two lines (the order of
  the two sensor rows on the way back was worked out, not seen). Then: three passes, then a run of several frames.
- **The live strip during OptiScan**: every pass shown by itself, the sensor line moving through the frame again,
  backwards in a backward pass.
- **Frames put upright when a scan opens** (`Scan.turn_new`): on film other than the one strip of six frames all the
  stored scans hold. Done when: a strip with pictures in all four positions, indoor and low-contrast frames
  included, opens with every sure frame upright and no frame turned wrongly; the threshold `orient.SURE` is set from
  what these frames give (the model's probability tops out near 0.925, the threshold is 0.90).
- **Export**: the strip and the large picture, a frame at full size, OptiSave on a normal and on an Ultra scan (the
  sizes it picks looked at by eye against the full-size TIFF), DNG opened in the raw converters the author uses, as scanned and finished.
- **What came over from the work on the SP-500** (2026-12-31; [editor.md](editor.md)): it has run with no scanner. On a strip of an OpticFilm:
  a preview and a scan in the new page; a frame cut by hand and by Auto crop, taken along by the next scan, and Without crop back to
  the window it was scanned with; the film's name in that next scan; an old scan put in order when it is opened, its dust marks still there.
  By eye, on frames of an OpticFilm, for so far only frames of the SP-500 were looked at: Highlights and Shadows (a sky, a white wall, a slide), Remove
  object, the Finished DNG in Lightroom. A TIFF Pack opened in the author's programs, saved there and opened here again.
- **Frames found by the picture, per holder** (`optiscan/film/framefind.py`; the author's decisions of 2026-12-18: the
  holder is chosen beside Frames in the Scan panel, Auto by default; a change finds the preview's frames anew and cuts
  the open scan anew at once, unless its frames were set in Cut; dust marks go with the film (`dust.Marks.follow`), as on
  the 135). Waits for the scanner to be unpacked. First trial: a preview in the panorama holder, then one long frame (up
  to 226 mm of the 255 mm pass); a slide holder, if one is in the box, to see whether its tab has one hole. Done when:
  the preview names the holder right, the long frame passes and joins, and the strip holder cuts as before.
- Left from before (CLAUDE.md, the list of what has not run on the scanner): `scan --dpi` 600 to 1800, `scan --strip`, Eject in the
  editor without waiting for the chip and the load after it, moves above 80 %.

## 2. The edits

Every control of the Edit window gone through on real frames of more than one film: colour, tone, curves, detail,
black and white film, the turn, the cut. Done when: each control does what its tip says in the page and in the
exported file (TIFF, JPEG, Instagram), and what is wrong is listed with the frame it was seen on.

## 3. Dust removal, and the 135i

- **Without infrared** (what there is: marks by hand and the LaMa repair laid into every export; the automatic
  finder was taken off the page 2026-12-13 and out of the code 2026-12-22, it took gaps in foliage for dust).
  Done when: the repair is judged frame by frame on frames of more than one film.
- **With infrared** (the 135i; the 8200i and 8300i are in 5.3; none of the three at hand; three owners' recordings of a 135i;
  `docs/protocol.md` from "The first recordings of a 135i" to "Infrared lines of a 135i read for dust"). The author's
  decisions (2026-12-18): the owners' logs go into the repository only with their word (they are in `recordings/` since
  2026-12-21); a line is stored as 5184 pixels; the write trials are made by the owner with the Intel Mac (issue 3) in trial
  builds of the app; plain scanning is released once it works on that scanner; the clock stays the vendor's and
  exposure is set by `LPERIOD`; both infrared modes are offered and the default is chosen by measurement; silver
  film gets no infrared dust; no razor-blade tests.
  - **Written** (2026-12-18): what the recordings answer ("The 135i recordings worked through"); the stored
    `infrared.raw`, the marks of the Dust window from it, the settings Infrared capture and its mode, the model in
    the Scanner panel; the stand-in scan `local/scans/135i-ir-20261217` (one Toggle frame, another owner's unit).
    Left: the repair from those marks judged on the frame.
  - **Where each step stands** (2026-12-22). The steps that ran are in `models.PROVEN` since 2026-12-22 (the
    author's decision: released as experimental from 0.2.0 on, one owner's word a model is enough). Any other is sent only by a build
    made with its name in `OPTISCAN_TRIAL` (`TRIAL` of the builds): `calibrate`, `8200i-fine`. "First", "second", "third" are the owners schabert68,
    alfonscarpio and jlwilliamsomaha. The number in the last column is the order for an owner. All of them went
    through on the first owner's on 2026-12-22 (Scanner Tester 0.10.0; `docs/protocol.md`, "The second run of our driver on that
    135i"). Left: a missed load asked for again. A second unit ran the app on Windows 11, from the
    sources with changes of its owner's (issue 26, 2026-12-23; the owner's report, no logs seen).

    | Step of a 135i | `OPTISCAN_TRIAL` | Written from | Ran on a real 135i | To try next, and what it tells |
    |---|---|---|---|---|
    | Start, load, quit, eject | `start`, `load`, `quit`, `eject` | recordings of all three | the first's, 2026-12-19 to 21; 4 loads of 18 missed by the rollers, then 29 of 29 on 2026-12-22 | 1. Three rounds without the switch, the holder taken out and put back: does a load missed by the rollers go through when it is asked for again |
    | The holder inside at switching on | `out` | VueScan on the second's, and our own reads | the first's, in the slot and deep inside, 2026-12-22 | 2. Switched on with the holder in the slot; later with it deep inside |
    | Scan at 1200 and 3600, a stop | `scan` | recordings of all three | the first's: whole scans, a stop at line 3728 | 3. Scan, eject and a new start, twice; two stops: the states after them |
    | Another scan with the holder inside | `again` besides | recordings of all three; after a stop VueScan only | the first's: after a scan, after a stop, a second preview, 2026-12-22 | 4. 1200 twice, 1200 after a stop, two previews: Preview pressed again in the app hangs on it |
    | The next strip straight after an eject | `reload` besides | four recordings of the second's | the first's, once, 2026-12-22 | 5. Scan, eject, the next strip, scan: saves the owner a Connect a strip |
    | Preview to the far end, frames on the way back | `preview`, `frames` | the 135's own passes; on no recording | the first's: a preview, two frames, crossings, a stop; six in a row, all whole, 2026-12-22 | 6. Two frames again: are they whole, now that the plan goes by `framescan.ahead_of`; then six in a row |
    | A frame at several exposures | the same | the same | 1, 2 and 4, 2026-12-22 (noise: `docs/protocol.md`) | 7. A frame at 1, 2 and 4: noise against exposure and where red runs full, which nobody has measured (T7) |
    | Scan with infrared (Toggle) | `infrared` | recordings of the first's and the third's | the first's, 72398 lines | with the next row on one frame: which of the two the 135i gets (below) |
    | Infrared pass of its own | `preview`, `frames` | the Mac driver read; on no recording | the first's, one frame at 1800 | places found against Toggle's on the same frame, at 1800 and 3600 (T8) |
    | Scan at 7200 | `ultra` besides | the third's and the second's | the first's, 72441 lines, 2026-12-22 | 8. Last: ten minutes, 4.6 GB; the piece of 1024 x 1024 shows how the two rows lie beside each other |
    | Frames at 7200 in the app | `ultra-frames` besides | the vendor's line of 7200 with our passes; on no recording | no | One frame at exposure 1 first: is it whole, do the rows lie right (a comb of 4 lines if not), the time; then exposure 2 and 4 against 3600 |
    | Scan at 600, 1800, 2400 | `scan` | the third's, the second's; 1800 the first's too | no | In no trial: the command line only |

  - **Not written for a 135i**, and why: the load with the lamp on (the ordinary load serves from the same state); a pass again
    without a new calibration (2 s to gain); a load after a scan at 7200 and its eject (on no recording); the scan with
    infrared below 3600 (on no recording); the vendor's own separate infrared pass (`NegativeIR`: on no recording, ours does
    its work); a pass over the whole holder in the app. Frames at 7200 in the app are written since 2026-12-28 and wait
    for a trial build (the row above).
  - **Questions for the author**:
    1. The fill of the 135's own frames. `picture/fill.py` reckons a frame at exposure 1 or 2 with the line gain of a whole
       pass (0xC000), `framescan.FramePasses` uses 0x8000 at every exposure: by the code the fill shown for them is 1.5
       times too high. Putting it right changes numbers the author reads every day.
    2. Toggle or the separate pass as the 135i's way. A scan of frames in the app makes the separate one, at 1800: it is the
       one that ran with our frames, and it costs about 10 s a frame where Toggle doubles the scan. Toggle is a pass over
       the whole holder, from the command line and the tester. No frame has both yet.
    3. The Windows tester. It records other programs and offers no trials of our driver. For those it would have to carry
       pyusb and libusb, and the person would have to put WinUSB in the place of Plustek's driver and back
       (`docs/linux-windows.md`), as AlLaguna did for the 8200i. The rule of 2026-12-13 leaves new features for Windows to
       the author's word.
    4. When a step enters `models.PROVEN`. Start, load, scan at 1200 and 3600, eject and quit have run on one 135i, start and
       scan on two 8200i's; until a step is in, no released app drives those scanners. (Settled 2026-12-22: the steps that ran are in, released as
       experimental from 0.2.0 on.)
  - **Written** (2026-12-19, `docs/protocol.md`, "The 135i's own sequences"; replayed against the first owner's
    recordings; what has run since is in the table): of step 1 the profile (`models.Profile`, `session.Shape`); of step 2 the cold
    start with no holder, the load of a holder pushed in afterwards, the quit with no scan made, and the transfers
    of the whole session at 3600 as a table, the scan that measures and drives (`calibrate.FrontEnd`,
    `scan.Scan` on the 135i's shape and levels, both plain recordings replayed with reads and pauses) and the quit
    after it. Also written that day: the model check as proven steps and trial builds
    (`models.step_allowed`, `OPTISCAN_TRIAL`), the stage from reads alone and the commands for a 135i
    (`optiscan/plustek/model135i/of135i.py`), the log of every step in the usbtrace format (`optiscan/core/runlog.py`), the start of a
    scanner the program had closed on with its start-up move, the load after it, 1200 dpi, the eject. Steps 1
    and 2 are written but for the load with the lamp on (a stop in a pass since 2026-12-20, the other resolutions and a
    second scan of a session since 2026-12-22). Steps 3 and 8 were written the same day at the author's word, on the 135's mechanics
    (`framescan.FramePasses` on a 135i's numbers, `optiscan/plustek/model135i/driver135i.py` for the editor: the preview that stays at
    the far end, the frames on the way back; steps `preview` and `frames` of the gate). Step 5
    was written that day too, as the vendor's Mac program made it (`optiscan/plustek/model135i/toggle.py`, `scan --infrared`, step
    `infrared` of the gate), and so were the two ways an owner tries all of it: Scanner Tester 0.6.0 with the
    driver's commands one at a time (`tools/tester/drive.py`) and a trial build of the app
    (`TRIAL=... zsh packaging/macos/build.sh`; `packaging/build.py --trial ...` on Linux and Windows).
    Order for an owner: the tester first, the app after its archive is read. The trial build `trial-4` (2026-12-22, for the 135i
    and the 8200i) has what was written up to that day. The app of `trial-3` previewed and scanned on schabert68's 135i on 2026-12-22, but showed nothing: `await` at the top of `prefs.js` on macOS 26 (docs/editor.md). To see: the same with the repaired page.
  - **To write, in this order** (each tried on recordings standing in for the scanner):
    1. A profile per model in `optiscan/plustek/models.py` for the sequence modules (registers, clock and its time limits,
       32 shading banks, `MAXWD` and `BUFSEL`, motor curve and ticks, front end, levels, row shift); the model
       check as a set of proven steps, a step entering after an owner's archive; every run on a 135i logged in
       the usbtrace format. The 135's trace tests pass unchanged.
    2. The vendor's sequences against the Mac driver's recordings: start, load with the push-out, calibrate,
       shading, the strip at 3600 and 1200, stop, quit, eject. Half steps, vendor levels, exposure 1.
    3. The strip of a 135i in the app, in the vendor's shape (stand-in from the Mac driver's recording).
    4. A probe of still lines with the motor off: lamp, reg 0x32 bit 5, reg 0x19 bit 3, `EXPB` (0x90-0x92) and
       `LPERIOD` changed one at a time.
    5. The Toggle pass as VueScan made it (LINCNT = 2 x pairs + 80, two tables, closing writes), split by
       `infrared.write_toggle`.
    6. Exposure by `LPERIOD` on the 135i (scan table, `BUFSEL`, limits; `EXPB` as trial T4 says). On record since
       2026-12-19: VueScan's pass at three times the period is byte for byte what `scan.pass_registers` and
       `scan.scan_table` make for exposure 3 (regs 0x90-0x92 at 11/14 of the period), and the light went up 2.9
       times ("The second recordings of the second 135i owner"). Left: the limits, and noise against exposure (T7).
    7. The separate infrared pass (the vendor's `NegativeIR`, read in the driver first), forward, at 3600, 1200 and
       600 along; a way of laying it on the colour that has one answer per frame.
       Written 2026-12-19 at the author's word (infrared as a channel of its own, as fast as the dust allows): the
       pass itself in `framescan.FramePasses` (`"infrared"`, 400-3600 along, the whole line across, its own
       shading table; "An infrared pass of its own" in `docs/protocol.md`); ran once on the first owner's scanner, at 1800.
       Reckoned on the one real frame: 1200 along with the whole line across finds 78 % of the places (86 % of
       their area) in a third of the time. Wired into the editor the same day (Settings: Separate pass, resolution 3600 or
       1800 as a scan has them; one infrared pass a frame after its colour passes, at exposure 1; `infrared.raw`
       from it), on the model only; the command line (`infrared`) and the laying across by the edges of the holder's
       window written the same day. Left: T8, 7200.
    8. Our own moves, the pass on the way back, 7200: each off on a 135i until tried.
  - **With the owner**, one new kind of risk per build, an archive after each (log and data of the whole run,
    every pass with its registers, state reads, times, the owner's answers); before any write the opening reads
    must be those of the recording; stops: a reply of 0x101 not on record, a motor bit past its limit, data that
    stops, a USB error, a sound the owner does not like; never the flash requests (0x8b). Passed on the first owner's scanner by
    2026-12-21: T0 to T3, T5 with its stop, the preview, the frames and the pass back of T10; T6 and T8 in part (one scan in Toggle, one
    separate pass at 1800, not of one frame).
    - T0 open and read. T1 the owner's own `open` sent again, then our start. T2 eject and load. T3 calibrate,
      dark and white lines (motor off).
    - T4 still lines, motor off: infrared alone, both lights, Toggle pairs, `EXPB` 0 to 14000, `LPERIOD` x1 to x4.
      Answers: what lights the infrared with 0x19 bit 3 clear; whether both lights can be on and what they add;
      what `EXPB` is; light and noise against exposure.
    - T5 the strip at 3600 in the vendor's shape, and a stop in a pass. **Plain scanning is released after it.**
    - T6 one frame plain and in Toggle. Measured again on this unit: the lag of the infrared, the thresholds,
      the colour of the Toggle lines against the plain ones.
    - T7 **the default exposure**: exposures 1, 1.5, 2, 3, 4 on that frame; the shortest after which the noise
      hardly falls, then the gain so the film base sits under the top of the scale; where red clips. Done when
      the default and the editor's choices for a 135i are written with their numbers.
    - T8 **infrared as fast as dust allows** (the aim is the fastest scan that still finds the dust): the separate
      pass at 3600, 1200 and 600 along, each counted against T6's Toggle frame (places, marked area, time, how
      exactly it lies on the colour). Time comes from fewer lines along, not from exposure: a line cannot get
      much shorter than the vendor's (no period below 14000 was ever sent), and in Toggle both lines take one
      period. Offline before it (done): 1200 keeps 57 % of the places, 600 33 %; made darker by arithmetic the
      frame keeps its places down to 1/8 of the light and gains false ones, so the infrared has light to spare.
      An infrared exposure per frame from the preview is written only if T8 shows frames differ.
    - T9 **black and white silver film** (infrared capture off for it; on for chromogenic film): a strip plain,
      in Toggle, with the separate pass and with both lights at once. What the infrared shows on silver; with
      both lights, noise and sharpness at the same time a pass, and time at the same noise.
    - T10 a preview and a frame by our fast move; the infrared pass on the way back, joined and judged.
      T11 and on: 7200 and our own improvements, one a build.
  - **Done** when (a) a strip of a 135i is scanned by a released app; (b) a frame scanned with infrared is
    repaired from its marks and judged; (c) one infrared mode is the default, for reasons written down: how the
    infrared lies on the colour, places found and area marked, the repair frame by frame, time, and the colour
    picture against a plain pass.

## 4. Ready for publication

- **Tracking errors**: a log file of the editor and of the Mac app (what was asked of the scanner, what stopped and
  why, tracebacks), a way to send it (a button that shows the file, an issue template that asks for it), the
  version and the commit in the log and in the page. Nothing is sent anywhere without the person doing it.
- **The models**: the turn model and LaMa lie in `local/models`, which is not in the repository,
  and the Mac app is built without them and without onnxruntime, so there the frames are turned by the guess from
  the sky only and nothing is repaired. Decide where the models come from (their licences, a download at first
  use or files in the app) and build the app with them.
- **The repository**: README brought up to what the editor does now; the licences of everything shipped; the
  install from a clean machine tried; a release with the app attached; issue templates; continuous tests.
- **What a stranger meets first**: a first start without a scanner, the messages when the scanner or QuickScan
  Plus is in the way, a scanner that is not a 135.

## 5. Trials after the audit of 2026-12-18

The audit of the whole code (`journal/2026-12-18/audit-whole-project.md`) and the fixes for work that was lost were
made without a scanner: tests on the model scanner and the simulation only. What follows is tried on real negatives,
on the page, and on other scanners and systems. Each scanner trial needs the author's agreement at the scanner. What
is seen goes to `journal/<date>/`, facts about the scanner to `docs/protocol.md`.

### 5.1 On the scanner, with real negatives (the 135)

One strip of six frames is enough for all of it; a second film (another stock, some frames dense, some thin) for the
last two.

- **A chain cut short keeps its whole frames** (`Driver._note_whole`, `joins.whole_frames`). Six frames at exposure
  2, Stop while frame 3 is read. Done when: the message names frames 1 and 2 as kept and 3 to 6 as not scanned, the
  scan opens with two frames that look as frames of a finished chain do, the holder is where a Stop left it before
  the fix (inside, at home) and the next Scan runs from there. Then the same with:
  - Eject in place of Stop (the holder comes out first, the frames are put together after it);
  - OptiScan on (a frame counts only when every pass of it is in: Stop in the second pass of frame 2 keeps frame 1
    alone);
  - the strip without idle moves, there and back (passes of one frame lie apart in the chain);
  - Ultra 7200;
  - Stop in the very first frame (nothing is kept, everything as before the fix).
  Written down each time: the time from Stop to the scan on the screen, and whether the message was seen before the
  page opened the scan (it flashes by in the simulation).
- **A frame joined while the next one is scanned** (`app/scanning/ahead.py`, "Join frames during the scan" in the settings; off
  until this trial). Three frames with OptiScan (two or three exposures each), once with it off and once on, without
  moving the film. Done when: the scan with it on ends without "no data after 1 s" and without a stop of the motor
  that is not heard with it off, the frames show no stripe or step across the film at the lines read while a frame was
  joined, the log says nothing of frames not joined during the scan, and the time from the last line to the open scan
  is written down for both.
- **A failure in a chain** keeps the frames too: the `no data after 1 s` case, if it shows itself; not provoked.
- **Closing the app during a chain**: the holder comes out as before and nothing is put together (by design: the join
  takes longer than the closing waits). Done when: the holder is out, no process is left after a minute, and the
  folder of the run is noted (it stays on the disk and is in no list: audit entry `app/scanning/scanner.py:1665`).
- **Frames added to a scan of the same film keep the work** (`carry_settings`, `carry_repair`, `Marks.adopt`). Scan
  frames 1 to 3; in Cut move a window by hand; in Edit correct them; in Dust mark frames 1 and 2 and repair frame 2.
  Then scan frame 4 of the same film. Done when, in the new scan: the hand-set window is the one that was set, the
  Edit settings fit it, the marks of frames 1 and 2 are there, and frame 2 shows as repaired at once, Check opening
  the repair without the model running. **The open question**: whether a kept frame is developed to the very same
  picture after frames are added (the streaks of the sensor are measured on the pass); if frame 2 comes up "not
  repaired yet", the cause is written down (which part of `Scan.frame_key` differs) and the rule is thought over.
  Then: frame 2 scanned again (its marks and repair are dropped, the others stay), and a frame added after one was
  removed on the Cut table (windows fall back to the planned ones: known limit).
- **A scan from the home sensor with the holder left in the strip** (never run; audit entry
  `optiscan/plustek/sequences/framescan.py:406`, not confirmed): `from_where` from home sends the passes 230 lines early, a correction
  measured only for a strip after its preview. Done when: a frame scanned this way lies where the preview says, or
  the offset is measured and written to `docs/protocol.md`.
- **Dust on real film**: a frame painted heavily (hundreds of strokes) keeps every mark after the page is opened
  again; a Repair that runs while the next frame is scanned, or while the scan is cut anew, loses no mark made
  meanwhile, and a frame cut anew during its Repair says so and writes nothing.
- **A second film**: all of the above once more on another stock, so that nothing rests on the one strip every stored
  scan holds.

### 5.2 Usability, on the page and in the built app

Walked through by the author on a real strip, start to export; each point is "as expected", or what was in the way.

- **What the audit walk found in the simulation**, looked at on the scanner: the frame table empty for seconds after
  the preview with nothing saying that the frames are being found; a scanned frame keeps its tick, so Scan would
  scan it again; the first move announced as `On to the next frame`; sharpness shown for a 300 dpi preview; `Repair
  this frame` lit with nothing marked; the errors in the console at every start (503) and during a frame (404,
  addresses not found out yet). For each: fix, or leave with the reason.
- **Cut**: Auto crop trims cuts only what Auto crop has cropped, and is remembered for the rest; after a plain Auto
  crop it does not ask. `Without crop` and `Auto crop` for all frames ask too; for one frame they do not.
- **Edit**: `Reset frame`, `Reset colour` and `Copy to all frames` are taken back by a second click on the same button, until
  anything else is changed or another frame is chosen. The button then says so in words ("Undo reset"), and the
  second click of a double click is not taken (2026-12-30).
- **Dust**: opens on the frame chosen in Edit, on a scan whose film numbers are not 1, 2, 3 (frames 2, 3 and 5
  scanned). The "NOT saved" message, with the server stopped for a moment: seen, and the marks sent with the next
  stroke; the marks are still lost if another frame is opened first (open: block the change, or send before it).
- **In the built Mac app** (pywebview): the question of Trim is the first `window.confirm` of the page and was never
  shown there. Done when it appears and both answers work. Closing the window during a pass: no question, the
  process lives on without a window (audit entry `packaging/optiscan_app.py:155`): decide what the person is told.
- **The page at 1440x780 and 1280x760** with the longer stop message ("... Frames 1 and 2 kept, 3 not scanned."):
  nothing scrolls, nothing is cut off.

### 5.3 Other scanners and systems

- **The 135i** (item 3 has what is written, what ran and what is next): the fixes of this section touch nothing that
  is sent to a scanner, so they ride along with the trial builds of the app for it: a stop keeps the frames
  read whole on that unit too. The editor's whole round on a 135i (`tests/editor/test_station135i.py`) has run on a made-up
  scanner only; of a real one it asks what the tester asks: `again`, `reload` and `out`. The carrying of marks and repairs
  is tried on a scan with `infrared.raw`: marks put in from the infrared picture stay with their frame when a frame is added.
- **Another unit of the 135**, when an owner offers one: the whole of 5.1 is not asked of a stranger; one chain of
  three frames with a Stop in the second, and the archive of the run.
- **Windows and Linux builds** (never run with a scanner): the check for running scanning programs asks `tasklist` on
  Windows since 2026-12-22 (`driver.running_programs`; before, no Windows build could connect), not tried there. On
  each system: Connect, Preview, one frame, a Stop, Eject; `carry_repair` on a disk where links are refused (it
  copies instead) and with the scans folder on another disk.
- **The OpticFilm 8300i** (no scanner at hand): written 2026-12-22 as another profile of the 8200i's driver
  (`of8200i.OF8300I`; `docs/protocol.md`, "The OpticFilm 8300i") from one owner's logs of another open driver on an 8300i SE (attached to
  issue 2, not in the repository). Our driver ran for the first time on 2026-12-26, on an owner's SE, in Scanner Tester 0.11.0: every
  step of the trial, without an error. At the author's word the steps are in `models.PROVEN` since then, and the editor takes an 8300i as
  it takes an 8200i.

  | Step of an 8300i | Its name | Written from | Ran on a real one | To try next, and what it tells |
  |---|---|---|---|---|
  | Start | `8300i-start` | the logs | one SE | |
  | Scan at 1200 | `8300i-scan` | the logs | one SE | The app: Connect, Preview, a film of three frames, Export |
  | A stop | `8300i-scan` | the 8200i's; on no log | one SE, at a quarter of the pass | |
  | Exposure 2, and a scan after it | `8300i-scan` | worked out from 1 and 4 | one SE | The exposures the editor picks, 1.7 and so on; then up to 8 |
  | Infrared at 1200 | `8300i-infrared` | the logs | one SE | Dust removal with it |
  | Scan at 3600 | `8300i-scan` | the logs | one SE | |
  | Scan at 7200 | `8300i-scan` | worked out; on no log | no | Whether it runs: lines of 62208 bytes, each asked for alone; the comb of the sensor's columns |
  | Scan at 600 | `8300i-scan` | worked out; on no log | no | Not needed: the editor's preview is made of a pass at 1200; the driver refuses 600 |

  Not written for it: a way home without the switch, a pass on the way back (both on no log).

- **The OpticFilm 8200i** (banenaa's Ai, issue 15, and AlLaguna's SE, issue 16; no scanner at hand): `optiscan/plustek/model8200i/of8200i.py`,
  `optiscan/plustek/model8200i/driver8200i.py`; `docs/protocol.md`, "The OpticFilm 8200i Ai". Scanner Tester's trials through 0.7.2 ran on the Ai,
  a checkout on Windows on the SE. The trial builds of the app went to banenaa from 2026-12-21 on;
  `trial-3` and Scanner Tester 0.10.0 ran on the Ai on 2026-12-22 (`docs/protocol.md`, "Run by our driver on the Ai").

  | Step of an 8200i | `OPTISCAN_TRIAL` | Written from | Ran on a real one | To try next, and what it tells |
  |---|---|---|---|---|
  | Start | `8200i-start` | VueScan on the Ai, 11 recordings | both | |
  | Scan at 600, 1200, 3600, a stop | `8200i-scan` | the same | both | The app: Connect, Preview, a film of three frames, Export |
  | Scan at 7200 | `8200i-scan` | the same | the SE, 6878 lines; the Ai to line 4075, stopped by hand | A whole one on the Ai. The window of 6881 lines; the comb of the sensor's columns laid right |
  | Exposure 2; 1.7, 3.7, 6.8 | `8200i-scan` | the same; worked out | 2 on both, the others on the Ai | The slow ones are loud: the row below |
  | A slow pass in eighth steps | `8200i-fine` | the 135 | no (Scanner Tester 0.11.0) | Exposure 3.7 as it is, then so: which is quieter. Into the editor only after that |
  | Scan at 1800 | `8200i-scan` | one recording | the Ai | |
  | Infrared at 3600 | `8200i-infrared` | the same | both | |
  | Infrared at 1200 | `8200i-infrared` | worked out from 600 and 3600 | the Ai | |
  | The start of a scanner that is started | `8200i-restart` | the 11 recordings open so | the Ai | |
  | The way home | `8200i-home` | one recording, VueScan on a Mac | the Ai, from beside the sensor | From farther away, after a pass that was cut |

  Not written for it: the infrared pass on the way back (on no recording; the reference is read before the carriage leaves
  it), 2400 in the editor (it cannot store it), a crop, and the holder for slides.

  How the editor's side came about (the author, 2026-12-20: "let's make our software support it"):
  - **First version**: a Mac trial build, a frame at a time, no infrared dust. The editor connects to an 8200i
    through `optiscan/plustek/model8200i/editor8200i.py` (the editor's calls over `driver8200i.Run`); the Scan tab shows Connect, Preview
    (600 dpi of the frame in the window), Scan (1200, 1800, 3600, 7200) and asks to push the holder to the
    next frame between scans; there is no Load, Eject or strip. Each scan is a frame of the same film, kept in the
    film's scan folder as the 135's frames are, so Cut, Edit, Dust and Export open it unchanged. A frame is put
    together from `pass.raw`: the colour rows laid over each other (red row i is green row i + k, blue row i is
    green row i - k, k = 24 x dpi / 7200; on banenaa's VueScan passes at 600, 1200 and 3600 and AlLaguna's own
    at 600 to 7200), at 3600 and 7200 the line as it comes. A simulated 8200i for the page. Done when: in the
    simulation a film of three frames goes from Connect to Export, and the trial build runs on banenaa's Mac.
    **Written 2026-12-20** (`optiscan/plustek/model8200i/editor8200i.py`, `Station.frame`, `/api/scanner/frame`, the Frame section of
    the Scan tab, `SimulatedDriver8200i` and `--simulate-model 8200i`, `tests/models/test_editor8200i.py`): in the
    simulation Connect, Preview and three frames at 3600 open in Cut and Edit and export as TIFFs of 4980 x 3415 at 3600 dpi. A frame is stored as the editor reads a 135's
    pass (`as_pass`: turned so that its lines run along the long side, 3600 dpi across in 5184 pixels, 10368 at
    7200, each colour laid where the 135's row lag puts it), so nothing of Cut, Edit, Dust and Export changed; the
    server takes such a scan's dpi from pass.json (scan.json "model": "8200i").
    **Written 2026-12-21**, all without the scanner: banenaa's own frame from VueScan's recorded passes laid through
    `aligned` and `as_pass` opens upright with its colour rows met (mirror not told from it); the infrared pass of a
    frame (Settings, Infrared capture) is laid beside it in `infrared.raw`, moved by the shift `infrared_layer`
    finds between the dark places of both (-1 line, 0 px on that frame), and the Dust tab put 81 dust marks and 3
    scratches on it from infrared (with `BAR` lines of holder before and after a frame: without them five
    scratches ran along its edges); Connect is refused while VueScan, SilverFast or QuickScan Plus runs
    (`driver.scan_app_running`), and an 8200i that reads as started before this driver started it is started again where
    the build has `8200i-restart`, else not scanned (`editor8200i.STARTED_ELSEWHERE`). The trial build and the message to banenaa: `journal/2026-12-21/`.
    **Written 2026-12-21** at the author's word, on the simulated scanner and the owner's recorded passes only: the
    exposure of a frame from its preview (Auto) and OptiScan for the 8200i (`docs/protocol.md`, "Exposure by the frame").
    The infrared pass of a frame is at 1200 dpi ("Infrared at a lower resolution") and is made by Preview ("Infrared after the preview"). None of it is in the trial build
    `trial-8200i-1`, all of it in `trial-2`.
  - **Then**: windows other than the recorded frame (crop, slides holder); Windows builds; the infrared shift
    checked on AlLaguna's logs (1 line and 2 px on his unit).

### 5.4 Left by the audit, fixed since

Fixed 2026-12-22 (on the model, not on the scanner): a full disk mid-pass ends the pass as a cancel does and free
space is checked before it (`driver.room_problem`, `DiskFull`); the files of a scan are written whole or not at all
(`optiscan/core/atomic.py`); a frame that reached into the last lines of the pass, where red and green have no lines of
their own any more, kept the scan from opening: it now ends where all three colours do (`frames.last_line`), one
kept in an earlier cut too, and the Cut table lets a frame go no further; `scan --plan --per-channel` joined the
sensor rows of a backward pass as those of a forward one.

A slide's contrast below 0.9 was the same in the file and on the page since 2026-12-19 already (`chain.Clean`); the grain
for its sharpening and softening was still measured in a flatter picture, until 2026-12-22 (`Scan.grain_level`).

## 6. Backlog

Set aside by the author; nothing here is begun before the author says so.

- **The exposures of OptiScan by the grain of the film** (set aside 2026-12-26). The sweep of a frame (`meter.frame_plan`)
  goes to the longest exposure any colour can take, up to 12. The last pass takes over half of the time and buys little.
  - Reckoned for a frame at 3.3, 5.5 and 12 from the noise of two repeated passes and the grain of one colour negative
    ("Scanner noise against film grain", `docs/protocol.md`), the moves not counted. Noise is that of blue and of the
    difference blue less green, in dense and thin places, against the first pass alone:

    | passes | minutes | noise in blue | colour noise |
    |---|---|---|---|
    | 3.3 | 1.7 | 1 | 1 |
    | 3.3, 5.5 | 4.5 | 0.88-0.92 | 0.84-0.87 |
    | 3.3, 5.5, 8 | 8.7 | 0.84-0.89 | 0.80-0.83 |
    | 3.3, 5.5, 12 | 10.7 | 0.83-0.89 | 0.80-0.83 |

  - The sensor's noise does not come back at long exposures: in the dark it is the same from 1 to 2.5 (measured), and the
    dark signal of 17 to 21 counts at 12 adds about 5 % to it (reckoned). What is left to see is grain.
  - The rule to try: the longest exposure without cut-off, then a further pass only while the noise of the sensor is above half
    of the grain. The preview gives the density (its dense places were within 1 to 13 % of the pass on six frames), not the
    grain, which is smeared at 300 dpi: that comes from a measured film, or from the first pass of the frame less the
    reckoned noise of the sensor. On the film above the rule ends at 3.3 and 5.5.
  - First, on the scanner: one frame at 3.3, 5.5, 8 and 12 (about 15 minutes) and the joins compared. Done when the noise of
    the joins is measured and the sweep stops where another pass no longer shows. The simpler way out is a limit of 8.
  - Slides are another case: their highlights are clear in all three colours, so the sweep is likely one pass, and by
    reckoning the deepest shadows (density 3.5 to 4) do not fit into it. They would need a long pass with the highlights cut
    off. No slide has been scanned yet.
