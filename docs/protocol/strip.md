# A strip without idle moves

How the editor scans from wherever the holder stands, where the pictures of such passes lie against each other, the runs on the scanner, and a program that scans through the editor.

Part of the [protocol notes](../protocol.md); the marks in square brackets that say where a statement comes from
are explained there.

## A strip without idle moves (written 2026-12-12, ran on the scanner the same day)

The author's wish of 2026-12-12: fewer moves of the holder that take no picture, more work on the computer. What
moves today in the editor, from the code, ["Holder load"](session.md#holder-load) and ["Frames in one go forward"](passes.md#frames-in-one-go-forward-written-2026-12-10-run-on-the-scanner-that-evening): the load (in and back), the preview pass (17 s),
the chip's return after it (15.5 s, idle), the fast move to the first frame (1.3 to 13 s, idle), the passes, the
chip's return after the last (2 to 15 s, idle), the quit move.

`python -m optiscan oneway` (`framescan.strip_preview`, `framescan.from_far_end`, `Driver.strip_preview`,
`strip_frames`, `strip_home`) leaves one idle move, the return at the very end:

1. One calibration at the home sensor with both rows of the sensor (`WideFramePasses`): the front end, the dark
   lines at the vendor's line period and at exposure 12, the open light.
2. The preview: the whole pass at 300 dpi from the home sensor in half steps, read with both rows (scan mode 03,
   no table in the chip), reg 0x02 = 10: no AGOHOME, the holder stays where the last line was taken.
   `optiscan/picture/wide.py` makes the preview of it as it makes a frame (the rows are 2 lines of 3600 apart,
   less than a line at 300: nothing is moved, the pairs are averaged).
3. The frames are measured on the computer (`meter`), the holder standing.
4. The first exposures backward (reg 0x02 = 14), from where the holder stands over the frames from the last to the
   first, each pass starting where the one before stopped; the second exposures forward (10) over the same lines;
   the third backward. The last pass has AGOHOME (30 forward, 34 backward) and the chip brings the holder home.
   The registers of sensor speed 2 are written then.

Why one calibration and why the preview at sensor speed 1: the open light can be read at the home sensor only
(away from it the film or the holder is over the sensor), so a scan started from the far end cannot calibrate
there. With the preview read the way the frames are, the calibration made before it serves both and nothing is
written between the preview and the first frame but what is written between any two passes of a run (the line
period back, 003=30). To the chip the whole strip is one run of "stay" and "here" passes with a pause in it.

Dark lines for exposures not known before the preview: they cannot be taken away from home (the still scans switch
motor power off). The dark level grows in a straight line with the exposure, measured on the dark lines of
`~/Documents/OptiScan/20261212-130317` (exposures 1, 2.9, 4.9, 10.8, 64 lines of 10368 pixels each): the lines at
2.9 and 4.9 against the line through 1 and 10.8, pixel by pixel, differ by 0.0 to 0.5 counts in the mean and 4.6
to 5.0 rms, where two halves of one block differ by 7.5 to 7.8 rms. So the run takes dark lines at 1 and 12 and
`wide.between` works out the rest.

What has run on the scanner before, one by one: "stay" and "here" passes forward at 300 and at 3600 dpi
(2026-12-10), forward and backward in turn at sensor speed 2 in quarter steps over one frame, and a backward pass
with AGOHOME (2026-12-07), frames at sensor speed 1 forward (2026-12-11). What is new, in the order the trial
meets it:

- a pass at 300 dpi in half steps with the registers of sensor speed 1, and from the home sensor without AGOHOME
  (does reg 0x101 lose the loader bit, does the motor stop at once);
- a wait of minutes with the holder away (in the editor: while the frames are chosen). Whether motor power stays
  on with reg 0x02 = 10 and what that does to the motor is not known;
- a pass in eighth steps after one in half steps in the same run (reg 0xa0 is written by every pass that is not
  in half steps);
- a backward pass at sensor speed 1, in eighth steps, over several frames, at exposures up to 12 (the same as for
  ["There and back in the editor"](there-and-back.md#there-and-back-in-the-editor-written-2026-12-12-not-run-on-the-scanner));
- where the picture of a backward pass started at the far end lies against the preview: `from_far_end` starts the
  first pass at the line the arithmetic gives (3019 x 12, held to the 36219 of a whole pass); a backward pass lay
  75 to 93 lines off a forward one. The frames must be laid by their pictures;
- `home_now` and a cancel in a backward pass that stays: a short backward pass with AGOHOME (64 lines).

Not solved: there is no fast move backward (none has run above 80 % of the curve), so the first pass begins at the
far end whatever lies between it and the last frame chosen (700 lines, 12 s at exposure 2.9, when the last frame
of the holder is chosen; a whole frame, 90 s, for every frame left out at that end), and a frame left out in the
middle is crossed by its neighbour's pass. When not every frame has the next exposure, the holder comes home and
those frames are passed from there (`there_and_back`). A scan that begins and ends its picture with backward
passes takes its sharpness along the holder from them: ["What the join keeps of the grain"](there-and-back.md#what-the-join-keeps-of-the-grain-2026-12-07) has one run in which a
backward pass looked softer. The trial is to say.

The trial, each step on the author's word: `oneway --preview-only` (calibration, preview, the holder home by the
short backward pass), then `oneway --frames 6 --single`, then `oneway --frames 5,6`, then with the further
exposures. The editor is not changed: its Preview and Scan run as before until this has passed.

### The runs on the scanner (2026-12-12) and the editor

Three runs of `oneway`, each from the state a pass leaves (`--after-pass`), film in the holder, all ending with
`0x101 = f8`:

- `--preview-only` (`local/scans/20261212-192238-oneway`): the preview of 3019 lines in 17.0 s, the motor stopped
  0.02 s after the last data, `0x101 = d0`, the holder stayed at the far end; six frames found; the short backward
  pass with AGOHOME brought the holder home in 12.2 s.
- `--frames 6 --single` (`20261212-192409-oneway`): frame 6 backward from the far end, 6013 lines at exposure 3 in
  101.0 s, no move before it, a pause of 0.5 s before the turn; the chip's return 10.4 s.
- `--frames 6` (`20261212-192711-oneway`): exposures 2, 4, 8 backward, forward, backward over the same lines: 67.4,
  134.7 and 269.4 s, 0.5 s of pause before each, return 10.8 s. `optiscan/picture/merge.py`: the second backward pass lies on the
  first to -1.3..0.0 lines; the forward pass 78.6..90.6 lines off them (26 of 29 blocks match in both).

Found on the way: the check of the passes refused the real preview (3019 lines at 300 dpi are 36228 lines of 3600,
nine more than a whole pass of 3600 has; the tests had a short preview) - a "home" pass may be the vendor's whole
pass. A pause of `TURN_PAUSE` = 0.5 s with the motor stopped comes before every pass that runs the other way than
the pass before it (the author's wish).

Where the picture lies: the frame scanned backward right after the preview has its picture 108 and 120 lines (two
runs) later than the lines it was sent over, measured against the preview (`late_by_preview` in `app/scanning/scanner.py`;
the far edge of the film agrees: line 35297 by the arithmetic, 35400 in the preview). `from_far_end` therefore sends
the bounds between the frames `FAR_END_EARLY` = 110 lines earlier, and the editor lays each frame where its picture
is in the preview.

The editor (`app/scanning/scanner.py`, `Station.one_way`): Preview is `Driver.strip_preview` (the picture of the strip comes
when the rows are joined, not line by line); Scan at 3600 or 1800 dpi with the holder waiting is
`Driver.strip_frames` over `framescan.from_far_end`; a single backward pass of a frame is turned round in
`join_passes`. Anything else that starts at the home sensor (Eject, a new preview, an Ultra scan, a preview of
frames, the calibration) brings the holder home first (`strip_home`); so does a wait of more than
`STRIP_WAIT_SECONDS` = 600 s after the preview and the closing of the app. Not run on the scanner: the editor's own
path, more than one frame in a chain, frames with different numbers of exposures, the wait limit. (The first two and the
wait limit have run since, on 2026-12-13: ["The run of 2026-12-13"](#the-run-of-2026-12-13-on-the-scanner-what-the-strip-plans-do-and-where-their-pictures-lie-hw).)


### A preview from where the holder stands (written 2026-12-12)

The preview of the frames ran that evening (the scans named in the next section) and on 2026-12-13
(["The run of 2026-12-13"](#the-run-of-2026-12-13-on-the-scanner-what-the-strip-plans-do-and-where-their-pictures-lie-hw)). As written:

The editor's second Preview (the frames at their own exposures) used to bring the holder home first. Now a pass
starts from where the holder is and only the direction changes:

- `framescan.from_far_end(frames, position, 300)`: the frames' preview from the far end, every pass backward at
  300 dpi ("dpi" 300, "reverse", "here"), each starting at the line the pass before stopped at; the last one has no
  "stay", so the chip brings the holder home. `Driver.strip_frames` develops them at 300 dpi. Frames with different
  numbers of exposures are previewed from the home sensor as before.
- `framescan.strip_preview_back` and `Driver.strip_preview` with a strip open: the whole preview backward from the
  far end, turned round and laid `FAR_END_EARLY` lines later into a whole pass of 3019 lines (`driver.whole_pass`).
- `_checked` allows a backward pass at 300 dpi; no backward pass at 300 dpi has run on the scanner, and the 110
  lines by which a backward picture lies later were measured at 3600 only.
- The editor draws the strip and the line of the pass while a preview with both rows runs (`on_data` of
  `Driver.strip_preview`); before, the picture came only when the pass was over.
- `from_far_end` took the windows of the editor's plan (neighbours overlap by their margins, the sixth may end
  past the pass) for frames out of order; only the order of their first lines is checked now.
- `framescan.preview_weave(frames, position)` plans every preview of the frames (from the home sensor and from
  the far end): the first exposures in one go, the second ones over the same lines the other way, the third as the
  first, home only after the last pass. A frame without an exposure at a level that lies on the way, and the strip
  between the far end and the last frame, are crossed at exposure 1 ("crossing", "pass_of_frame" -1): the editor
  shows and joins nothing of them. Before, the holder came home between the exposures (`chain_sweeps` at 300).
- While a later pass of a frame runs the editor shows only the colours that pass is made for (those whose limit
  in the plan is at or above its exposure), brought to the light of the first pass: red is full in the passes for
  green and blue and made red stripes of the live picture.
- The page follows a backward pass (`pass.backward`, `at_fine`): the line and Follow go up the strip with it.
- Full resolution while a scan of frames at sensor speed 1 runs (2026-12-13, in simulation only, not run on the
  scanner): the Scan window's crops (`/api/raw/crop.jpg?source=live`) come from `frame-N-sensor.raw` as the driver
  flushes it (`Station.raw_window`): the first pass of each frame, the two rows brought together and averaged as
  `optiscan/picture/wide.py` does after the run. A backward pass fills a region from its far side: the crop is the
  part read so far, with `X-More` until the region is whole. The levels of the still lines are used when they are
  on the disk: in a strip those of the preview's folder (an older calibration than the run's when a scan left the
  strip open); a run from the home sensor writes its still lines only when it ends, so its crops are the samples as
  the sensor gave them (no shading) until the passes are joined. Before, a pass at speed 1 showed only the rough
  picture (one line and pixel in ten), soft when enlarged.

### Every scan from where the holder stands (written 2026-12-12)

What ran of it on 2026-12-13, with the plan of the next section (at 7200 one frame, with no crossing before it): ["The run of 2026-12-13"](#the-run-of-2026-12-13-on-the-scanner-what-the-strip-plans-do-and-where-their-pictures-lie-hw).
As written:

The author, the installed app on the scanner, 2026-12-12 (late): the Scan button of one frame still had the holder
come out to the home sensor and the scan begin from the start. What the code did (the scans of that evening in
`~/Documents/OptiScan` agree):

- Ultra resolution (7200 dpi) never went on in the strip: `Station._scan_frames` brought the holder home from the
  far end (`strip_home`), calibrated again at the home sensor and ran `chain_sweeps` at 7200, where every further
  exposure of a lone frame is a run of its own. Scan `20261212-234532`, frame 6 alone in ultra with OptiScan 3, 5, 11
  right after the preview `-234351`: the holder home, a new calibration (dark lines at 3, 5, 11), then three times
  the fast move from the home sensor, a pass of 11026 lines at 7200 and the chip's return. This is the scan
  complained of.
- At 3600 dpi after a preview (`from_far_end` as it was): the pass of the last frame chosen ran from where the holder
  stood, the far end, so its first exposure scanned at 3600 dpi everything between the far end and the frame, and
  the second and third went from the frame up to the far end and down again. Frame 5 alone with 3, 5, 11: three
  passes of about 11600 lines instead of 5520, some 20 minutes instead of 10. A frame left out between two chosen
  ones was scanned at its neighbour's exposure; once not every frame had the next exposure, the holder came home
  and the rest went out again from the home sensor.
- The last pass always had AGOHOME: after any scan the holder was home and the strip closed, so the next frame
  began with a new calibration at the home sensor and the fast move (`Driver.scan_frames`). So did a scan after the
  editor's preview of the frames (`preview_weave`, home after its last pass): scans `20261212-233813` and
  `-234159` began that way after the previews of the frames `-233716` and `-233913`.

Now (`framescan.from_where`, `framescan.ultra_weave`, `Station._scan_frames`):

- Every frame has one stretch (`frame_bounds`), its own lines and margins, the same for all its passes; frames next
  to each other (or closer than `CROSS_LEAST` = 600 lines) meet half way. Every bound lies a whole number of lines
  of 300 dpi from where the holder stands. At 3600 the stretch is sent `FAR_END_EARLY` lines early as before; at
  7200, where every pass runs forward, not.
- Whatever lies on the way and is not scanned at that level (from the holder to the frames, a frame left out, a
  frame without a further exposure, at 7200 the way back to the start of a frame) is crossed by a pass at 300 dpi
  and exposure 1 ("crossing", the data dropped by the join): 12 times as quick as a pass at 3600 and exposure 1.
  A way shorter than `CROSS_LEAST` between the holder and the frames goes into the frame's pass instead.
- 3600: the holder goes to the nearer end of the frames, the first exposures run over all of them towards the other
  end, the further ones back and forth over the frames that have them. 7200 (ultra): a crossing to the first frame,
  the first exposures forward over all frames, a crossing back to the first frame with a second exposure, and so on.
  In neither does the holder come home in between. From the home sensor (no strip open) ultra makes the same plan
  after the fast move to the first frame, in a run of its own, the chip's return after the last pass.
- A run of 3600 dpi with both rows of the sensor (`WideFramePasses.two_rows`) may have passes at 7200 with "dpi"
  7200: the calibration does not depend on the run's dpi, and a pass sets the registers of its own dpi as in a run
  of 7200 (same eighth steps).
- In the editor the last pass stays (reg 0x02 = 10 or 14): the strip stays open where the holder stopped
  (`Driver.strip_position`, `FramePasses.position`), and the next Scan of any frames, ultra or not, goes on from
  there with the preview's calibration, forward or backward. So does the editor's preview of the frames from the
  far end (when every frame lies before the holder), and the scan after it. Eject, a whole Preview (from anywhere
  but the far end, `Driver.strip_far`), Calibrate, a preview of frames beyond the holder and the closing of the app
  bring the holder home first (`strip_home`: the short backward pass with AGOHOME), and so does a wait of
  `STRIP_WAIT_SECONDS` after the last scan. Stop in a pass that stays brings it home as before
  (`_cancelled_away`). `python -m optiscan oneway` still ends with the holder home.

Examples from the far end (six frames as the evening's preview found them): frame 5 alone with OptiScan 3, 5, 11 at
3600: a crossing of 510 lines of 300 dpi backward (about 3 s), then 5520 lines backward at 3, forward at 5,
backward at 11; the holder waits at the near end of frame 5. Frame 6 next: a crossing forward over 5376 lines (448
of 300 dpi), frame 6 forward; or frame 1: a crossing backward, frame 1 backward. Frame 6 alone in ultra with 3, 5,
11: a crossing of 513 lines back to the start of frame 6, 11016 lines of 7200 forward at 3, a crossing of 459 back,
forward at 5, the same again at 11; the holder waits at the end of frame 6.

What has run of it, one by one: backward passes at 3600 from the far end after the preview, crossings and backward
passes at 300 dpi after the preview (the editor's previews of the frames that evening: scans `20261212-222710`,
`-225149`, `-233716`, `-233913`, one exposure per frame, the holder home after them), forward passes at 3600 one
after another at sensor speed 1, passes at 7200 with both rows after a fast move, a pass in eighth steps after one
in half steps, a wait of minutes with the holder away after the preview. New: a pass at 3600 or 7200 right after a
crossing at 300, a forward crossing at sensor speed 1, two backward passes at 3600 one after the other, a pass at
7200 in the strip's run of 3600, a crossing in a run of 7200, the strip left open after passes of frames and the
wait there, `home_now` from among the frames. A scan after the wait limit or after Stop still starts at the home
sensor (3600: `there_and_back`, the holder home after it).

### One plan from wherever the holder stands (written 2026-12-13)

What ran of it the same day: ["The run of 2026-12-13"](#the-run-of-2026-12-13-on-the-scanner-what-the-strip-plans-do-and-where-their-pictures-lie-hw). As written:

A review of the Scan tab on the plan of preview `20261213-002751` found the holder still jerking back and forth:

- From the home sensor (after Stop, after the 10-minute wait, after Calibrate, after a preview of frames that began
  there) a Scan at 3600 or 1800 still ran `there_and_back`: home between frames that are not neighbours, home after
  every Scan, and so a new calibration and a fast move before the next one.
- A preview of frames after any Scan went home first: frame 6's preview span ends at line 35976 and no scan leaves
  the holder past 35727, so "frames all before the holder" never held with frame 6 ticked.
- Every exposure level went over all chosen frames: OptiScan on frames 1 and 6 crossed the whole strip twice
  (600 + 21480 + 21480 lines), on frame 6 alone among six it crossed back over frames 2 to 5.
- The ▶ of the next row (the holder 180 lines into the next frame's stretch, before its cut) crossed 15 lines back
  at 300 dpi and turned twice.

Now:

- `framescan.from_where(frames, None, stay=True)`: from the home sensor the same plan after one fast move to the first
  frame's stretch (the stretches sent `FAR_END_EARLY` early, as from the strip). `Driver.scan_frames(..., stay=True)`
  (sensor speed 1 only) makes it a run with `open_end` and keeps it as the open strip, as `strip_preview` does; the
  next Scan goes on with `strip_frames` and this calibration. The editor uses it for 3600 and 1800 from the home
  sensor; such frames are placed by the preview as those from the strip are. Ultra from the home sensor is still
  `ultra_weave` in a run of 7200 that ends at the home sensor (a run of 7200 left open would take the following
  passes of 3600 at 7200).
- `framescan.frame_runs`: neighbours (by number, or closer than `CROSS_LEAST`) with as many exposures make a run;
  `from_where`, `ultra_weave` and `preview_weave` weave the levels of one run where the holder meets it, then go on to
  the next run. Crossings only join runs, or get past a run after an even number of exposures. On the plan above:
  OptiScan on 1 and 6 from the far end 600 + 21300 lines of crossing, frames 2 and 5 with OptiScan 5964 + 10572.
  More turns than before (each run turns on its own), far less travel.
- `preview_weave` from a holder among the frames: when a frame reaches beyond the holder, a crossing at 300 dpi
  forward to where the last frame's stretch ends (its end `FAR_END_EARLY` early), then backward as from the far end;
  the strip stays open. The last frame's stretch from the far end is no longer taken early twice (it ended about 220
  lines early, now 110).
- The holder a little way into the first frame's stretch, at least `INTO_LEAST` = 32 lines before the frame's cut:
  the frame's passes start where it stands, forward, no crossing back (`from_where`, `ultra_weave`); backward into the
  last frame's stretch the same when it stands `FAR_END_EARLY` + 32 lines past the cut. Rows 3 to 6 in turn after a
  preview now go on without a turn; rows 6 to 1 keep their crossing of 14-16 lines (the backward picture lies late).
- `Driver`: the strip is given up on any failure in a strip part (a USB error, not only an abort) and on `close()`,
  so a reconnect reads the state again; `strip_home` reads reg 0x101 before it writes and refuses with the loader or
  the motor bit set. `scan_frames` refuses while a strip is open.
- The editor: an Eject pressed while no pass reads (the way home, the join, the development) brings the holder out
  once the job is done; closing the app during a job stops its pass, waits for it and then brings the holder home;
  the wait timer runs again when the way home was refused.

New on the scanner: a run from the home sensor left open after passes of frames (the fast move, passes that stay,
crossings), `preview_weave`'s forward crossing at 300 dpi followed by backward passes in the strip, a forward 3600
pass starting a few lines into a frame's stretch right after the pass before. Not changed: the cancel's short pass
(forward at the pass's own dpi after a forward pass that stays), the backward whole preview from the far end with
AGOHOME (Stop in it is still the bare motor stop), the cut-state tolerance of `FrontEnd.expect` after every pass.

## The run of 2026-12-13 on the scanner: what the strip plans do and where their pictures lie **[hw]**

One load, film in the holder, no Eject, through the editor's API (scans in `local/scans/rev-1213`).

- Preview from home (24 s, holder left at the far end), six frames at 3600 backward in a row with no move between
  them (536 s), one frame from among the frames (a 300 dpi crossing of 7.6 s, then the pass), a frame with three
  exposures forward, backward, forward in place, a frame at 7200 right after a 3600 pass with no crossing between,
  a preview of the frames from among the frames (a crossing, six backward passes, three passes there and back on
  one frame), Stop in a pass of the strip (4 s and 13 s; the holder home, 0x101 = f8, 0x32 = 9d), the holder brought
  home after ten minutes without a scan. No pass went home between frames and none calibrated again.
- **The preview lies early.** The frames of a 300 dpi preview from home are at lines 288..292 for frame 1, not at the
  304 `scan.ramp_lag` gives: against a 3600 pass from home the preview's picture is about 97 lines of 3600 early
  (`frames.PREVIEW_LATE` = -8.1 lines of 300). With the old sign no window of any preview since 2026-12-11 was found
  (the defaults were kept) and every plan's cut lay about 190 lines off.
- **A 3600 pass of the strip lies late.** Against the frame's cut the picture came 227 lines late for the backward
  passes and 242 for a forward pass after a crossing (`framescan.FAR_END_EARLY` = 230, 110 before; the editor looks
  for the frame in the preview 384 lines either way, 192 before, which was not enough: the frames stayed where the
  arithmetic put them, 210 lines off their windows). With both: a frame alone +7/+11 lines off its window, joined
  from three passes +10/+13, at 7200 +38/+27 lines of 7200.
- **A 300 dpi pass of the strip lies early**, not late: sent as the 3600 passes are, the frames of the preview of the
  frames lay 27 to 32 lines of 300 after their windows; `framescan.PREVIEW_EARLY` = -120 lines of 3600 puts them
  within a line.
- **A pass that clips only in the thinnest places.** Frame 5 joined from exposures 2.9, 4.9 and 10.8 had red 3 % low
  at 32000, 8 % at 41000 and 12 % at 47000 against the pass at 2.9 alone (green and blue within 1 %): red of the
  4.9 pass was full in a hundredth of the blocks, which `merge.fit_scale` did not take for clipping. It now also
  looks at the brightest hundredth of the blocks; the same frame scanned again: red within 0.8 % at every level.

## Frames for NegPy through the editor's HTTP (written 2026-12-14, ran on the scanner the same day) **[hw]**

NegPy (https://github.com/marcinz606/NegPy, GPL-3) has scanner backends of its own. Its OpticFilm 135 backend
(`negpy/infrastructure/scanners/optiscan_backend.py`, NegPy pull request #1799, from the fork
`sasha-nordiclab/NegPy`) does not open USB: it drives this editor's server over HTTP, as its plusteck backend drives
plusteck for the 135i. Everything sent to the scanner is the editor's own jobs (`Station`); nothing new goes to the
chip.

What NegPy calls, in order:

- `GET /api/scanner`; `POST /api/scanner/connect` when not connected (reads the state only).
- Preview of the strip: `POST prepare` when the holder is not in (cold start, then the wait for the holder),
  `POST new-strip`, `POST scan {"dpi": 300, "exposure": 1}` (no `mirror`: the server takes the side of the newest
  scan, `handover.last_side`), `GET plan?scan=NAME` (the plan of that preview, with its side), then
  `GET negative?scan=NAME&frame=N` for each of the six windows.
- A frame: `POST frames {"name": preview, "frames": [{"exposure": advised or 0, "colours": ...}], "ultra", "half"}`
  with one frame chosen, then `GET negative?scan=FOLDER&frame=N` of the folder the job wrote. NegPy 3600 = the normal
  scan, 7200 = `ultra`, 1800 = `half`; NegPy's Adaptive Multi-Exposure = `colours` (not with `ultra`).
- `POST eject` after the batch.

`GET /api/scanner/negative` (`app/scans/handover.py`) is the frame as an uncompressed 16-bit RGB TIFF: the samples cut as the
DNG export cuts them (`negative.window` with the streak factors and bad columns of the open scan, mirrored for the
side, not turned), nothing developed. A frame of a 300 dpi preview is cut from the plan's window without the streak
factors. 409 while a job still writes into that folder.

### The runs of 2026-12-14

Before the first run the scanner answered with 0x01 = 22, 0x101 = f8, 0x32 = 9f: initialised and not switched off
since the day before. Nothing was sent; after the author switched it off and on: gpio 00, 0x01 = 00, 0x101 = 48
(the holder 10-15 mm in the slot).

1. From NegPy's `ScannerService` (no window): start and load (the holder pushed in 16 s after the start), preview
   (17 s of pass, six frames of six), frame 2 at 3600 dpi at the advised exposure 3.7 (134 s in all: calibration,
   the move, a 115 s pass, the join), frame 4 at 3600 with `colours` (passes at 3.2, 5 and 11.7, 642 s in all),
   frame 5 at 1800 at 3.3 (103 s), eject. The holder came out (the author saw it). No sample at the top of the
   scale (highest 46435), 3484 x 5100 px at 3600, 1741 x 2545 at 1800.
2. The author in NegPy's window, the same load: Scan of the six frames as one batch; NegPy asks for one frame at a
   time, so six `frames` jobs of one frame each, about two minutes a frame (11:11 to 11:24), no error.

A batch of one frame per job leaves a folder per job, each holding every frame scanned on the strip so far (the
frames add up on the last scan of the same film): six frames one by one made folders of 198 MB to 1.1 GB, 3.9 GB in
all for one strip, where one job of six frames makes one folder of 1.1 GB. Every job also calibrates again before
its frame.
