# The editor: notes on what its parts do

Short notes on parts of the editor (`app/`) that are not obvious from the page. What the scanner does is in
`docs/protocol.md`; what is still to try is in `docs/plan.md`. Written 2026-12-12; "tried" says where.

What is dated 2026-12-29 to 2026-12-31 below was written while scans of a Fujifilm Frontier SP-500 were worked on, and taken over
for the OpticFilms on 2026-12-31. None of it has run with a scanner. Highlights and Shadows, Remove object and the Finished DNG were tried
on frames of the SP-500 only, on no scan of an OpticFilm yet.

## Scan: the live strip while a frame is passed several times (OptiScan)

Every pass of a frame is shown by itself as it comes: the rows of a later pass take the place of the rows of the
pass before (`Station._over` in `app/scanning/scanner.py`, fetched by the page through `strip_changes`), as the sensor gave
them and not scaled by the exposure. At sensor speed 1 (3600 and 7200) the rows get the dark level and the gain of the still lines first
(`LivePicture._levels_now`, since 2026-12-31), as the crops at full size over them do: every exposure then has the light of the
finished scan. Before, the crops lay on the lighter rough picture as dark rectangles. The line of the sensor follows the pass that runs; in a backward pass it
goes from the far end of the frame down. At 3600 dpi the later passes run back and forth
as `framescan.from_where` plans them (since 2026-12-13). Tried in the simulation.

## Scan: the holder waits where the last pass stopped

After Preview, and after every Scan of frames that went on from there (the frame buttons of the list too, ultra
resolution too), the holder stays where the last pass stopped and the next Scan goes on from there with the
preview's calibration: a quick pass at 300 dpi crosses what is not scanned, then the frames' passes
(`framescan.from_where`, `ultra_weave`). Eject, a whole Preview, Calibrate, closing the app and ten minutes
without a scan bring it home first. See "Every scan from where the holder stands" in `docs/protocol.md`. Tried in
the simulation only.

## Opening a scan made before

**Open a scan…** stands at the right of the top bar in every window (since 2026-12-31). It opens a window with the scans folder, a line for each scan, the
newest first, the one that is open marked; Another folder… opens one from anywhere, TIFF Pack… a file of Export. A click on a line opens the scan. Until then
the list was a side tab of Scan: once a scan was open it was out of sight, and nobody found the way to the next one.

- The scan opens in the window one is in; opened from Scan it stays in Scan, which shows the scan's pass. Only the scan made of a TIFF Pack
  goes on in Edit from there: one frame has nothing left to scan. From Dust too it goes on in Edit: Dust can be shown only once a frame is there.
- The free room of the disk and Earlier copies… stand in this window too, under the folder the scans are kept in.
- The corrections of the scan on screen are saved before another is opened (`openOnServer` in `scanner.js`). One that cannot be
  opened is said in that window, and the scan on screen stays.
- Delete project… in Export does not forget the strip in the scanner unless the scan deleted was one of it (`Station.works_with`).
- The Frames table stays that of the strip in the scanner (`Station.plan`), so the next frames are scanned as if nothing else were
  open. A scan that ends is opened in the place of the one on screen, whose corrections are saved.

## Scan: working on while the scanner scans

- A scan that ends while another window than Scan shows is not opened (`scanner.js`, `hold`): the bar at the top says "Frames 3 and 4 scanned ·
  Show" (`#scanned-note`). A click there, or going to Scan while the scanner is idle, takes it (`takeHeld`), in the same window
  and on the frame with the same number on the film; Cut is loaded anew. With nothing open, or in Scan, it opens at once as before.
  While a dust repair runs it waits: the repair writes into the scan on screen.
- The server remembers what was not opened yet (`Station.snapshot`, "unopened"), so a page loaded anew says it again. Frames of
  several scans in a row add up there: each is made from the one before.
- A new scan takes the corrections, turns, cut and dust marks of the one before when it is put together. What is changed after that is
  taken over when another scan is opened, at New strip and when the program closes (`Station.bring_late`, `app/scanning/later.py`): each file's time of
  writing is compared with that of the first copying, noted in the new scan's scan.json as "took". Dust marks of frames scanned
  again stay behind. A cut with another count of frames is not taken over, its corrections are, by the numbers on the film.
- A frame that stays keeps its lines up to the edge of its window (`joins.staying`); the margins of a pass laid beside it
  used to go over them, 173 lines in the simulated strip.
- A button of the scanner pressed while a preview waits to be shown takes the preview first, then does what it does.

## Scan: the room on the disk

- `app/scans/room.py`. A scan of frames is a whole strip (1.1 GB at 3600), made as a clone on APFS, a full copy elsewhere, where the room for that
  is asked before the scanner moves (`Station._no_room`). Less than 10 GB free is said in the top bar.
- An earlier copy is a scan of the same film (scan.json "of") and dpi whose every frame has the same bytes in a newer one, colour and
  infrared, with no change made in it since, no exports or links inside, and not in use. The list compares some lines of each frame, the removal all of them.
- Nothing goes by itself. Sizes are the blocks of the files; clones share theirs, so less may come free.

## Scan: when something fails, and when the app is closed

Written 2026-12-22, tried on the model of the scanner and in the simulation only.

- The computer does not go to sleep by itself while a job of the scanner runs or while the holder waits in the strip
  (`desktop.Awake`; the display may go dark, and closing the lid still sends a laptop to sleep). A Mac that is sent to sleep
  stops the scan first, as Stop does (`desktop.on_sleep`, `Station.falls_asleep`); an Eject pressed before keeps its way
  out, and a pass of a 135i goes on.
- A failure is told as what it is (`scanner.fault`): the USB, the disk, the memory or the program itself. When it came
  in the middle of a pass the motor has stopped with the holder inside: the message says the way out, and after the
  next Connect only Eject is offered (`Station._broken`).
- Passes that were read are not lost when their rows cannot be joined (`driver.NotDeveloped`): the join is tried once
  more, the holder keeps its known place, and `passes.json` names the passes read whole until every one is joined.
- A fault in the live picture stays there (`Station._live`): the pass goes on, the log of the Scan panel says it once.
- A disk that fills up ends the pass as Stop does, also when it is found full only at the flush or the close of a file.
- A scans folder kept by iCloud Drive (Documents is, on many Macs) may lose the contents of its files while a scan runs. A
  mapped file then ends Python with a bus error (issue 31, 2026-12-24), so nothing is mapped while the scanner works
  (`optiscan/core/stored.py`): the scan the frames are laid over gives its rows before the first pass (`FramesJob.lay_over`), the
  crops of the live picture read what they show (`stored.Lines`). The joins after the passes still map their files
  (`stored.mapped`), each brought back to the disk first: a file taken away during a join could still end the program, with
  the passes on the disk or in iCloud. `desktop.cloud_of` tells such a folder; the note under Scans folder in Settings and
  the one in the top bar (until it is clicked) say so. Tried with files
  cut short under the program, not in iCloud.
- The default scans folder is `~/OptiScan`, in the home folder itself, which neither iCloud Drive nor OneDrive keeps (since
  2026-12-24; before `~/Documents/OptiScan`). At its first start with the new default the application takes the page's choices
  and the calibration along, leaves the scans where they are and says where that is, in Settings and once in the top bar
  (`leave_documents`, `scans_before` of `settings.json`). A folder the person chose stays. Choices or a calibration that
  could not be read there (a file iCloud Drive took off the disk, the Mac offline) are noted (`not_carried`), named in
  Settings, and asked for again at every start; choices that come late go under those made since (issue 40). Until 0.3.3 they
  were left behind without a word; a calibration the new folder still lacks comes with the next start.
- Closing the window while the scanner works asks first: Stop and close, or Keep open. The window then stays until the
  scanner is at rest: the pass is stopped, the frames read whole are put together (for as long as it takes), the holder
  comes out (`Station.release`). With nothing at work but a holder inside the window stays too, until the holder is out.
  An export or a dust repair at work (`GET /api/work`) is asked about as well: Close when done, Close now, or Keep open; and a
  scan it works on is not deleted (409). Stop and close waits for the export too.
- Closing with a scan open and nothing at work asks nothing: the corrections made a moment ago are saved and the window closes (`closeNow`
  in `export.js`). Until 2026-12-29 it asked "Delete project?" about a scan just made. That evening a film of 20 frames went from the disk in
  the second the window closed, most likely by that question, and its last frame had not been exported.
- A scan is deleted by Export › Delete project… only, and goes into the Trash (the Recycle Bin of Windows, `desktop.to_trash`). Where the system has
  none, a network disk for one, it stays and the page says so. Its room on the disk is free when the Trash is emptied. Earlier copies… removes for
  good, as before: it is there to make room, and a newer scan holds every line. Both are written into the log ("deleted: …", "deleted for good: …").
  Tried on macOS; the calls for Windows and Linux are written from the documents of these systems.

## The step of the quick moves

"Motor steps" (Settings, General; `motorstep` in editor.json, "vendor" or "fine") sets the step in which the holder is moved quickly:
in, out, to a frame and home after a pass. `Station._motor_step` reads it before every job and holds it for the job
(`moves.chosen`). Since 2026-12-26 it is the vendor's half steps unless the person chose eighth steps, which the editor used
before ("The long way home in eighth steps" in protocol.md). The passes are made in eighth steps either way. The mixture has run on the
models of the scanners only. The commands of `python -m optiscan` keep eighth steps (`--half-step-moves`).

## Scan: the frames there and back, or forward only

Written 2026-12-25, tried on the models of the scanners only. "Passes of the frames" (Settings, General, "Being tried";
`passorder` in editor.json, "both" or "forward", read before every scan) says how a strip is scanned at 3600 and 1800 dpi:

- **There and back** (as ever): the frames on the way back from the far end, further exposures and the infrared to and fro.
- **Forward only**: the holder goes back empty at 300 dpi and every pass of every frame runs forward, the infrared too. For a
  scanner whose first frame after the turn comes out aside and turned (one owner's 135i, issue 26: 48 pixels and half a
  degree). The editor moves a colour pass along the film only, so it cannot put such a frame right.
- By the reckoning it takes 15 to 41 s more for six frames: 378 s for 363 at one exposure, 1421 for 1385 at three with infrared.
- When it does not fit from where the holder stands (`framescan.forward_fits`; many scans of one strip without a new
  Preview) or a pass would run past the end (`framescan.within_the_pass`), the scan runs there and back and says so. 7200 is always forward; a preview and an 8200i are not touched.
- How the passes are laid: `docs/protocol.md`, "Where the pictures of a strip lie".

## Scan: how the frames of a preview are found

`optiscan/film/framefind.py`; since 2026-12-26 the number and the length of the frames follow from the breaks between them.
Tried on drawn maps and on three stored previews of one owner's 135i (three frames of 59 mm, twice; four of 36 mm in an
open holder), not on a scanner. The strip holder with film in it is cut as before.

- A break is a run of lines clear from side to side. In an open holder one of 0.15 mm counts too, where it leaves
  frames of a known length, and clear film may be up to 15 % darker than the clearest when the line is even.
- Every way to cut the film at its breaks has a price (`_divide`): a frame of an unknown length, frames of different
  lengths, a break left inside a frame. The cheapest is taken. Known are 18, 24, 36, 59 and 65 mm, and any length the
  breaks themselves repeat.
- A dark place of a picture is as clear as a break, but its edges are ragged (`_straight`): 0.00 to 0.21 at such places of
  the stored films, 0.50 to 1.00 at their breaks. It is cut at only when the lengths speak for it.
- Film without a break is one frame, up to the whole holder. Not told apart: a straight clear band across one long
  picture of no known length, and a break. Merge in Cut joins it again.
- Clear film longer than a gap is no frame; a piece under 16 mm at the end of the film is left out and noted.
- A window of the strip holder that is open light has no film: it keeps its number, is not ticked and not counted.
- The base of the film, its densest place and its exposure are not measured on that light, nor on the light past the end of
  the film in its last window; a frame's own black, white and middle are those of its film (`negative.without_light`,
  2026-12-26; negatives only). Light at the top of the scale is told by its level. Clipped in a pass longer than the
  preview's it reads less (43300, 46300, 47500 at 3.6 on a 135i) and is told by being the same line after line.
- A scan opened before keeps its frames when it has settings; without any, and with Without crop, they are found anew.

## Scan: a frame joined while the next one is scanned (off)

Written 2026-12-22, not run with a scanner. "Join frames during the scan" (Settings, General, "Being tried";
`joinahead` in editor.json) is off until it is switched on. The passes of a frame are then put together while the
scanner reads the next one (`app/scanning/ahead.py`), and what is left at the end of a scan is the frame that was read last.

- For the 135, scans of frames at 3600 and 1800 dpi. Not for a preview, ultra resolution or a pass with infrared.
- It is done by a process of its own at a low priority, by the same functions, in the folder `ahead` of the scan. The
  file is the same to the byte (`tests/editor/test_ahead.py`), and nothing else is sent to the scanner.
- The sensor's files stay until the frame is taken over. When anything goes wrong (the process dies, a frame takes too
  long, the still lines at the end of the run are not those the frame was made with) the frames are made after the
  scan as always, and the log of the Scan panel says so. A scan cut short throws the folder away.
- Measured on a Mac without a scanner: a frame of three passes takes 13 s beside a writer at the pace of the quickest
  scan (15.8 MB/s); the longest single write to the disk was then 51 ms, alone 2.4 ms. Whether the scanner minds such
  a wait is what a trial has to show.

## Scan: a scanner fed by hand (OpticFilm 8200i, 8300i)

Written 2026-12-20 to 22, on the simulated scanner and owners' recorded passes; run by an owner on an 8200i Ai on
2026-12-22 (`trial-3`). From 0.2.0 on the usual build scans with an 8200i, as an experiment. With an 8300i too, from
0.3.5 on: its steps ran on an owner's scanner on 2026-12-26, one at a time in Scanner Tester; the editor has not met one
yet. The steps: [plan.md](plan.md), 5.3.

- **Connect** (`Driver8200i.prepare`): a scanner just switched on is started; an 8200i that another program or an earlier run
  left started is started again; an 8200i whose carriage is away from home gets it back. Each only where the build may send
  that step; else the page asks to switch the scanner off for 30 s, on, then Connect, and so it always does for an 8300i whose
  carriage is away: no recording has its way home. An 8300i that reads as ready is scanned as it is.
- **Resolutions**: 1200, 1800, 3600 and 7200 on an 8200i, 1200, 3600 and 7200 on an 8300i. The preview is a picture of 600 dpi: a pass at
  600 on an 8200i, one at 1200 with each two pixels and lines made one on an 8300i, on which 600 has never run (2 s more). 2400 is on an 8200i's
  recording and is refused: a stored pass has 3600 dpi across, and the pictures are made of whole numbers of its pixels.
- **Exposure**: up to 8, at 7200 up to 4.6 on an 8200i and 4.3 on an 8300i. The lines of a pass take, at exposure 1:

  | dpi | 1200 | 1800 | 3600 | 7200 |
  |---|---|---|---|---|
  | 8200i | 6.4 s | 9.6 s | 19.3 s | 77.1 s |
  | 8300i | 4.5 s | | 13.6 s | 54.4 s |

  The calibration, the moves and the way home take some 9 s more.
- **On no recording**, and named so by the driver (`not_recorded`): exposures other than 1 and 2 on an 8200i, 1 and 4
  on an 8300i, which has taken 2 at 1200 as well; infrared at 1200 on an 8200i; 7200 on an 8300i.
  A resolution or exposure on no recording is told once per resolution as a note and is in the frame's entry of `scan.json`.
- **One scan per resolution of a film**: going from 1200 to 3600 and back adds to the earlier scan at 1200; New strip begins
  new ones. The scanner cannot tell two films apart: without New strip a changed film is added to the earlier scan.
- **A frame is kept when a later pass fails** or is stopped (an OptiScan pass, the infrared pass): the message says what is
  missing, `scan.json` has the passes made and `infrared: missing`. Only a failure of the first pass leaves nothing.
- **The picture while it is scanned**: the rows of a colour pass at 300 dpi, raw samples, as they come (`scanner.HandPicture`,
  `GET /api/scanner/hand`), lying as in the stored scan; then the scan opens at the frame just added. An infrared pass is not
  shown. A frame without its infrared picture is marked "no infrared" on its card in Edit and in the hint of Scan quality.
- **On the page** the resolutions, the longest exposures and the times come from the scanner connected (`offers`); a resolution on
  no recording says "not tried on this scanner yet" in its tip. The scanner's own buttons press Preview (QuickScan) and Scan frame
  (IntelliScan) until the person sets them otherwise (Settings, Scanner buttons: a row for Preview and one for the scan, each with the
  button that makes it or None; the rows of a 135 and 135i offer their three film buttons, and only the scanner that answered is
  shown. Kept with the page's settings as {button: action}; the server only names the press. Eject is not set there); an 8300i sends the same two bytes, and that they mean the same buttons is taken from the 8200i. Scan quality says
  "Converter fill as scanned".
- **The window of an 8300i** is the whole width of the sensor, so its holder is seen around the film. Each frame's window in Cut is
  put on what the holder leaves open, found by the light at its four edges (`editor8200i._opening`); film as dark as the holder
  gets the place both holders seen so far leave open. The whole frame is stored.
- A new frame can move the film's base, and with it the look of the frames before it: Edit says so once, at the foot of its column.
- A pass that breaks off with the carriage home leaves the scanner ready: the frame is scanned again at once. Else the driver's
  way out is told (`way_out`), and after "switch off and on" the next Connect opens the scanner anew. A carriage that did not
  come home is not sent for a second time by Connect: the scanner is to be switched off for 30 s first.
- Ctrl-C, Stop or a read that fails while the chip brings the carriage home stops nothing: the way home is waited out.
- An 8200i whose lamp another program left on is started again before a scan. The picture of a pass is not kept in the log
  folders (`<scans>/<model>-logs`), only the log and the calibration lines.
- **Emulsion**: *Down* turns the picture of these scanners over, *Up* does not, the reverse of the 135 (until 2026-12-22 it was the
  same, and a film lying emulsion down came out mirrored). A scan made before keeps the way round it was stored with, and so shows
  the other word; choosing the other side of an open scan turns it over.
- A scanner that does not answer while nothing was under way, or is not found, may be asleep (orange light): the message says to press
  its IntelliScan button, then Connect.
- **No streaks taken out**: the columns of such a scan are lines of the carriage, not pixels of the sensor. The correction for a
  135 put 0.3 % (up to 1.8 %) of the shapes of one frame into the others, and the file of bad columns does not fit either.
- Frames scanned at 7200 before 2026-12-22 have jagged edges, a comb of 4 lines between even and odd columns
  (`docs/protocol.md`, "The columns at 7200 dpi"). Newer ones have not; stored scans are not rewritten.

## Scan: an OpticFilm 135i

The page is a 135's. What is the scanner's own, by its driver (`optiscan/plustek/model135i/driver135i.py`; on a made-up scanner only but for what
[plan.md](plan.md), item 3, lists as run):

- Connect starts the scanner first and then asks for the holder. A holder that stood at the slot when the scanner was
  switched on comes an inch out: it is taken out and pushed in again. One left deep inside takes several presses of Eject.
- After Eject the next holder is loaded by itself only in a build with the step `reload`; else Connect is pressed first.
- Frames at 3600 and 1800, exposure 8 at the longest. A whole pass, 7200 dpi and Calibrate are refused before anything is
  planned (7200 is offered in a build with the step `ultra-frames`, written 2026-12-28 and run on no scanner: the holder
  comes home from where the preview left it, and the frames are a run of their own from the home sensor, every pass forward); the calibration of the sensor is made from an open scan. What the driver had to change of the exposures asked for
  is told as a note and kept in `scan.json`.
- Infrared is a pass of its own for each frame, at 1800 when nothing is chosen. The preview takes the white lines it needs: when
  Infrared is switched on between Preview and Scan, the scan goes on without it and says so, and the next Preview puts it right.
  The vendor's way (Toggle) is a step of the command line and the Scanner Tester, not of the editor.
- Stop during a pass on its way home is answered at the home sensor: the page says "Stopping: the holder comes home first", and the
  button "Stopping…" until the scanner is done (an 8200i's and 8300i's too).
- With the holder left inside, Eject is the button of the next step, an inch a press. Calibrate is not on the page, 7200 only in a build with `ultra-frames`.
- Settings, General, Infrared shows only the ways the scanner can take it; "Choose…" there means that the way chosen earlier is not
  one of them, and scans go without infrared until another is chosen.
- Scan quality says "Pixel not measured on this model": only the converter's fill is known.
- A second run of passes from the home sensor needs the step `again` in the build; without it the page asks for Eject and Connect
  between them.

## The colours of a film: one set of numbers whatever the scan

The look of a frame (densest place, film base, the balance of the colours, the exposure; `develop.measure`) is
the film's, not the frame's. A scan made of a preview (scan.json "of") takes them from that preview, measured as
the preview opens in the editor (its cut, its streaks taken out; `openscan.strip_numbers`), whatever the scan holds:
one frame or all, 300, 3600 or 7200 dpi, one pass or more. Only the black, the white and the pivot of each frame
are measured on the frame's own picture. A scan with no preview measures its own.

- A pass at 3600 dpi or more is measured on its previews (binned 3: 1200 per inch, 2400 for a wide pass), one at
  300 dpi at 300 dpi (`openscan.measure_binning`). The margin left out and the step between samples
  (`negative.inner`) are in proportion to the frame's size: 40 pixels and every fourth at 1200 dpi. Until
  2026-12-13 they were fixed in pixels, and a 300 dpi scan binned to 100 dpi was measured on 64 samples a frame:
  crushed blacks, blown whites, acid reds.
- Rows and columns whose mean green is below `frames.THRESHOLD` (the holder, the zeros of lines no pass went over
  when a window lies off its frame) are left out of the measure (`negative.film_only`): they once made a frame
  scanned alone flat grey.
- **A film scanned by hand** grows by a frame at a time, and its frames have no preview of the whole strip. Its two ends are kept
  in scan.json (`base`; `joins.film_base`) and stand while frames come: a frame moves them only when its base is clearer by
  more than 5 % or its densest place denser by more than 10 %, and the exposure is kept until the light of all frames lies
  more than 1.5 times off. The bases of one strip's frames differ by 3 % (0.968 to 1.013, the scan of 2026-12-09). The film is
  taken to hold at least a density of 0.87, 1.00, 1.06 above its base in red, green, blue: read off a 135's strip (0.88,
  1.00, 1.06) and a 135i's (0.85, 1.05, 1.19), both colour negatives, and used for black and white unchecked. Without crop
  for all frames measures anew. Tried on that scan's six frames laid as an 8200i's, the last first: the first frame's picture moved by 0.5
  of 255 when the second came and not after; before 2026-12-22 by 24.5, then by up to 2.2.
- The cutting table's positive is kept per side of the film and made again when the numbers change at two
  significant digits (`Scan.table_key`); the Edit strip draws each frame with its own black, white and pivot.
- Tried on the stored scans of 2026-12-12/13 (frame 6 of one film): six frames at 300 dpi, the frame alone at
  3600 forward and backward, at 7200, the six frames at 3600 all take low 6360-6440 / 2095-2146 / 1020-1045 and
  exposure 30.8-31.2; the median brightness of the frame is 0.51-0.53 at 3600 and 7200, 0.54-0.56 at 300 dpi.

## The kind of film: Colour, B&W, Positive

Every scan says in its `scan.json` what its film is (`"film"`: `colour`, `bw`, `positive`; scans made before 2026-12-13
say `"bw": true/false`). There are two choices since 2026-12-26:

- **Scan, Film**: the film in the scanner. The scans to come take it (`editor.json`, `film`), and so does the open scan
  while it is of that film (`Station.in_scanner`: until the holder comes out, with a scanner fed by hand until New
  strip). A scan made before is left alone.
- **Edit › Film, Kind**: the open scan, whatever is in the scanner. When it is of the film in the scanner, the choice for the
  scans to come goes along.

Before, one choice did both, and a scan named its film only when it had been changed by hand: an owner's colour scan came
up black and white while black and white film was scanned (issue 5). A scan that still does not name its film is taken for
the choice in the Scan window when it is first opened, and keeps it from then on (`Scan.keep_film`).

- Colour and B&W are the same negative with the same numbers; B&W only takes the colour and the colour corrections out
  of the settings (`chain.mono`).
- Positive is a slide (E6). The picture is the light the film lets through (`develop.measure_slide`,
  `develop.slide_density`): white is the clearest place of the strip (99.9th percentile, the lightest of the three
  colours, the same for the three), black is no light, no balance is taken from the pictures and no exposure factor is
  applied; the frames stay as light or dark as they are on the film. It goes through the same chain and shader as a
  negative: the density handed to them is 1 + log10(light) / 2.5 with the spread of the three colours (`chain.PURITY`)
  taken back beforehand, which gives the light back to within 1e-6. Contrast and Saturation are counted from the
  film's own (`chain.slide`): the defaults 1.80 and 1.15 leave the slide as it is.
- The numbers of a positive are not those of a negative, so the meta and the strip of the cache are kept apart
  (`-pos`), and changing to or from Positive opens the scan anew (the page loads again).
- The scanner works the same for a slide: the meter takes the clearest place of a frame, which on a slide is its
  highlights, so a light slide gets exposure 1 and a dense one more.
- Not tried on a slide: no E6 film was at hand on 2026-12-13; a negative opened as Positive shows the orange film
  as it is. Open light reads the same in the three colours (65349, 65393, 65406 at exposure 1), which is what the one
  white for the three colours rests on. Only the strip holder is known; the holder for mounted slides is not.

## The name of the film

Edit › Film, **Name**: which film the open scan is of, for instance "Kodak Gold 200" (`app/scanning/filmname.py`, `POST /api/film-name`). The person
writes it; no scanner tells it and none is guessed. It is `film_name` in `scan.json`.

- The name goes to every scan of the same film: those that lead to the same first scan by `"of"`. Scans made of the film later take it from
  there. Emptied, it goes from all of them. The preview and the scan of an 8200i or 8300i have no `"of"`: each is named for itself.
- It changes no colour.

Where the export writes it:

| Format | Where |
|---|---|
| DNG | ImageDescription (270), `dc:description` in the XMP packet, UserComment (0x9286) in an EXIF directory as "Film: …", and our notes |
| TIFF, JPEG, Instagram | ImageDescription |
| TIFF Pack | ImageDescription, `dc:description`, and the notes (`"film"`): the scan made of the pack has the name again |

ImageDescription and `dc:description` are the caption of a picture. EXIF has no field for a film. UserComment is its field for free words about
the picture, so the film stands there with "Film:" before it; LensModel, ISOSpeedRatings and the like say something else and are not used.
Without a name none of these fields is written. The text is UTF-8 (UTF-16 in UserComment). `exiftool` and macOS (`sips`)
read it, also in Cyrillic, and `exiftool -validate` has nothing against the DNG. **Not checked**: whether Lightroom, Photoshop and Capture One show it.

## The folder of a scan

It holds the scan itself (`pass.raw`, `scan.json`, `cut.json`, `edit.json`, `turns.json`), `OptiScan data` with the program's working copies
(`app-cache`, `dust-marks`), and `Export` with what was exported beside the scan. `app/system/scanfolder.py` says where each lies and nothing else does.

- Up to 0.3.6 `app-cache`, `dust-marks` and `export` lay beside `pass.raw`. Such a folder is put in order when the scan is opened
  (`scanfolder.tidy`, `Handler.tidied` in `app/server.py`): by renames inside it, nothing is copied. Not while the scan is on the screen, scanned,
  exported or repaired. On a disk that cannot be written the things are used where they lie.
- **Going back**: a version up to 0.3.6 opens a scan put in order with its frames, cut and corrections, but **does not find its dust marks**, nor the
  repairs, and makes its cache anew. Nothing is lost: the marks are in `OptiScan data/dust-marks`. Those painted there meanwhile are kept beside
  as `dust-marks <date>` when this version opens the scan again, and the Dust window names that folder (`#marks-aside`).
- What else is new in the files, and passed over by a version up to 0.3.6: `how` and `removed` in `cut.json`; `film_name`, and `whole` and `way` of a
  frame, in `scan.json`; `highlights` and `shadows` in `edit.json`, lost when that version saves the frame; marks of the kind `object`, lost
  in the same way.
- In `editor.json`: `folds` (which sections are open, in place of `folded`, which is still read), `edit_more`, `narrow` (smaller steps when one goes
  back), `export_to` (the folder of each film). The folders kept for the formats are taken out.

## Cut: frames put upright

`app/scans/orient.py` asks a model (`local/models/orientation_model_v2_0.9882.onnx`, onnxruntime) how many quarter turns a
frame is turned. The frame is asked about in all four positions; the turn is taken when the four answers agree
and their mean probability is at least `SURE`.

- When a scan opens, every frame nobody has turned yet is asked once and turned (`Scan.turn_new`); who turned a
  frame last is kept in `turns.json` of the scan ("auto" or "hand"). A frame turned by hand is never turned
  again; an unsure frame is asked again at the next opening.
- "Turn frames upright" in the settings window switches this off and on (editor.json, `autoturn`). The cut table
  has no button for it; `POST /api/upright` (every frame not turned by hand, with an undo) is kept in the server.
- Without the model or onnxruntime (the Mac app as it is built now) no frame is turned.
- Tried on the stored scans, 2026-12-12: 24 frames (the same six pictures in four scans, two of them turned a
  quarter left, two a quarter right), all upright, every answer near 0.92. One film is not enough to set `SURE`.

## Cut: Without crop and Auto crop

Since 2026-12-30, asked for by the author. Two buttons, for all frames or for the chosen one ("All frames", "This frame"); the one that is in
force is lit, and the line under the heading counts the frames of each kind.

- **Without crop** (until then "Find again") is what every new scan begins with: the window the frame was found or laid in. A scan of chosen
  frames goes back to the windows it was scanned with, and nothing is searched for; in a preview or a pass over the whole strip, and in a film of
  an 8200i or 8300i, the frames are found anew. The corrections stay.
- **Auto crop** brings a frame in to its picture. For one frame the first search takes as long as for all; it is kept (`auto-crop*.json`).
  Frames pressed one after another meanwhile wait their turn (`queue` in `cut.js`), and a box moved by hand meanwhile stays where
  the hand left it.
- For the chosen frame alone the others stay as they are cut, and nothing is asked. It is refused, with the reason, where the box of a
  neighbour reaches in or the scan has nothing.
- `cut.json` says of every window how it came to be (`how`: "whole", "auto", "hand"; `Scan._ways`), for the buttons and for the question before
  frames set by hand are dropped. A cut of an earlier version has no `how`: what is not a window of `scan.json` counts as set by hand, an
  Auto crop of then too, until it is pressed again. `removed` counts the frames taken out, for the question too: they come back when all
  frames are cut anew.
- **Auto crop trims** trims anew what Auto crop has cropped, and crops nothing: when one of the frames it is for was not cropped so, the choice
  is remembered for the next Auto crop, and the note says that. Until 2026-12-30 (as "Trim the edges") choosing a trim cropped every frame.
- When a later scan takes a frame along as the person cut it, the window it was scanned with stays beside the cut in `scan.json`
  (`whole`, with `way` for how it was cut: `joins.with_cut`), so that Without crop finds the way back. In a scan where an earlier version
  took a cut along there is no `whole`: Without crop leaves that frame as it was cut then.
- **Tried** on stored scans and in the simulation only, not on a new scan of a scanner.

## Cut: the page stays as it is

- Another frame, or the same one turned: the large picture of before stays until the first picture of the new one is
  loaded (960 pixels, about 100 ms the first time; the frames on either side are loaded ahead and are there at the
  click), then the sharp part, then the whole preview. Until 2026-12-22 there was an empty black view in between.
- A frame changed again before its picture has come (turned twice in a row): only the last asking is shown. The one
  before gives up after whatever it was waiting for (`cutview.js`, `refresh`; issue 34: the shape of the first turn lay
  under the sharp picture of the second).
- A frame added, taken away, split or merged is taken in place: the page is not loaded anew, the chosen frame, the tab
  and the zoom stay. A frame dragged with the mouse becomes the chosen one.
- One step back for a frame removed: Put it back, or Ctrl/Cmd+Z (issue 47). A button of its own beside Remove, there until the frames are
  changed again. The server remembers what its last cut took out (`Scan.put_cut`, by the window, in memory) and gives a frame that comes back
  in the very same window its corrections and turn again; the dust marks wait in `marks.json` as for every cut (`Marks.rehome`).
- For all frames, Auto crop, Without crop and Auto crop trims ask first when they would drop frames set by hand. A scan made frame by frame
  writes its own `cut.json`; that one is not taken for the person's (`Scan.cut_info`, `custom`).
- The choice of Auto crop trims is kept between scans, and a new scan is not cropped by itself: it takes its windows from
  what the preview found (`Station.plan`), not from the preview's cut, so a trim made there is not in it either. The note
  under the buttons says so while a trim is chosen and nobody has cut the frames (issue 36).
- The numbers on the boxes are those on the film, as everywhere else on the page.

## Edit: the correction cells

- Three layouts (view bar, under More tools; key T goes through them; `ring.js` `geometry`): **Large** (the default since 2026-12-22): the
  picture as it is now, large in the middle, a correction in each small picture beside it, on the side of its colour;
  **Tiles**: all of one size; **Ring**: one picture cut into wedges. Nothing is drawn beyond the cells: until 2026-12-22
  the board of tiles was laid again in grey at its sides so that a sliding tile left no empty place, and it looked crooked.
- A click on a small picture brings it into the middle in 0.24 s (0.32 until 2026-12-30), over the picture that was there; another frame, layout,
  step, zoom or view comes in over the old picture in 0.16 s. A click while a picture is still on its way ends that way at once, and the new
  one begins from the picture that is right by then (2026-12-30: quick clicks looked stuck). Nothing moves with "Reduce motion" of the system.
- **What a small picture does stands on it in words** (Red, Darker, More contrast), and the line above says it with the step ("Redder by 20").
  Tone has four: darker and lighter, less and more contrast. Until 2026-12-30 it had eight, half of them both at once, told apart by black and
  white dots that nobody understood.
- **The colour wheel** in the corner is a second way to the same: a click on a colour is a click on its picture.
- **The step** goes from large to small, 20, 10, 5, 2.5, and every frame begins with 20 (Settings › General chooses another). When a
  correction brings a frame back to where it has been, the step has shown both sides of what is wanted, and the next smaller one takes its
  place, for this frame and for Colour and Tone apart (`correct` in `main.js`). A step chosen by hand stays until then; a reset begins anew, and
  Undo reset brings the step back too. "Smaller steps when you go back" in the settings switches it off: then one step holds for all frames.
- **The panel** (2026-12-30) begins with what is used most: brightness, contrast, saturation, colour. What puts something back stands beside its
  number, large, in words and yellow, and only while there is something to put back. Detail, Curves and Film are folded, and their headings say
  what is set in them. The three layouts, Shadows / Mids / Highs, Cells and the sRGB proof are under More tools; one that is not as usual
  stays in sight. Film › Other scans… opens the same window as Open a scan… at the top.
- The three numbers of the colour are called Red, Green and Blue, as the pictures are. They are the cyan, magenta and yellow of the files
  (`cmy`): a filter of a darkroom works the other way round, and more cyan made the picture redder.
- The small picture of the whole frame at the upper right is there only when a part of the frame is shown.
- While another window is shown Edit draws nothing and asks for no picture: choosing a frame in Cut cost 24 MB of density
  and the drawing of them before 2026-12-22.
- **Reset colour**, above the steps of red, green and blue (2026-12-29): puts these three back to 0 in the whole picture and in the
  shadows, mids and highs. Brightness (of the ranges too), contrast, saturation, curves, detail and the turn stay (`withoutColour` in `ring.js`). A second
  click takes it back, as with Reset frame. Not there while the frame has no colour correction, nor for a black and white film.
  Reset brightness (that of the ranges too), Reset contrast and Reset saturation do the same for theirs. The second click of a double click is not taken.
- Moving and zooming the view does not end the one step back of Reset frame, Reset colour and Copy to all frames.
- Copy to all frames asks first when another frame holds corrections of its own, other than those the last copy brought (issue 47).
- A save that got no answer, or was refused, shows "Not saved" in red and is made again every two seconds, never while the frames get other numbers.
- The Stop of a scan does not ask (considered in issue 47): it must work at once when something grinds, and the frames read to their end are kept.
- The keys of the cells, the zoom and the steps work in Edit only; in another window they changed it unseen.
- Held `\` shows the frame without its corrections, as Reset frame would leave it (its turn and its place in the view stay),
  and so does the picture pressed in the plain look (Space). A look only: no setting is changed (`setBefore`, 2026-12-24).
- The shader is checked against `optiscan/picture/chain.py` in all three layouts (`/?check`, or `await selfCheck()`).

## Edit: what is learned from the exports

Written on 2026-12-27 (`app/scans/learn.py`, `tests/editor/test_learn.py`). Small corrections on top of Auto, reckoned from the frames the person
exported before and offered for other frames. Auto itself (`develop.measure_auto`) is not changed.

What the person sees:

- Settings › General › Being tried: "Learn from my exports" (`learn` in `editor.json`), **off until it is switched on**, with how much
  there is, and Forget. Off: nothing is noted at an export and nothing shows in Edit. Forget removes the examples, no picture changes.
- Switched on, Edit has a row under the number of the frame: "Corrections: Auto | Learned", and what Learned would set, as the
  sliders show it, from how many frames and strips. **Nothing is applied before Learned is pressed**: every frame opens with Auto, as
  ever. Learned takes the place of the corrections the frame has, Auto takes them all off, Reset takes either step back. With nothing
  to apply the button is grey and the line under it says why.
- Applied, they are the person's corrections like any other: they stay when the setting is switched off, and an export of them
  is an example again.

What is kept, all of it on this computer:

- `learned.jsonl` in the scans folder, a line for each exported frame, the last export of a frame in place of the earlier: three
  numbers of how its Auto picture looked, what Auto measured and the settings it was exported with. No picture. It goes along to
  another scans folder that has none (`server.carry_choices`), and not into a report of a problem.
- Only exports are examples (the author's choice): a frame corrected and left is not. One exported as Auto gave it is an example
  too, of no correction; a DNG as scanned alone is none unless the frame was corrected, because it holds the negative. A scan opened from
  outside the scans folder may be someone else's and is not learned from.
- Each kind of film and each model of scanner learns for itself. The examples carry the version of Auto (`learn.AUTO`): corrections
  of another Auto say nothing of this one's. A test holds what Auto gives to numbers and fails when it changes: raise `AUTO` then.
- The page asks for the frame on the screen (`GET /api/frame/N/learned`, `Scan.learned`) when it is chosen, and again when Edit is
  shown after another window.

How they are reckoned (`learn.Model`; a model of 360 examples takes 0.12 s once, a frame a few ms):

- Brightness, contrast, the brightness of the tones and the master curve go by likeness: a ridge regression on the three numbers
  (how far Auto moved the frame against its strip, the middle and the spread of its brightness), each example weighted by how
  like it is, drawn to no correction by the weight of three frames.
- Colour, saturation, sharpness, grain, microcontrast and the colour curves are one mean for all frames, drawn to none in the
  same way. They never go by what is in the picture: a balance taken from the subject turned warm and green strips blue and violet
  until 2026-12-13, and learned corrections must not bring that back.
- Every kind of correction has to prove itself: each strip is foretold from the others and held against what the person did there. Only
  the share that came nearer than Auto is used, less when some strips disagree, and (n - 1) / n of it for n strips. So one strip
  teaches nothing, strips corrected in opposite ways teach nothing, and the corrections grow as strips agree.
- They are capped whatever was done (`learn.PARTS`): brightness 25, contrast 0.6, saturation 0.3, colour 12 and so on.

What it was compared with, on the author's own edits (read only):

- There are few: under the present Auto, nine corrected frames of two strips, corrected in opposite ways. Edits made before
  2026-12-13 were made on another Auto and cannot be compared.
- Mean difference (dE) of the whole picture from the author's own version, a strip foretold from the other only: Auto 11.9;
  weighted means 13.1 to 13.9; ridge regressions 12.5 to 16.8; a small neural network 18.8 to 20.4. Nothing came nearer than
  Auto, the network was the worst and is not used. The way chosen, without its proof, gives 13.3; with it no correction at
  all, 11.9, the same as Auto.
- So **it is not shown on real edits that Learned comes nearer to what a person wants**, and it stays off until switched on.
  Shown is, on made-up people (not evidence for real ones): with a steady taste the difference left is 1.00 of Auto's after one
  strip, 0.79 after two, 0.53 after five, 0.41 after ten; without a steady taste it stays 1.00, and with a whim of its own for
  every strip it is at most 1.02 (the network:
  1.16 to 1.38). To be looked at again when some ten strips are exported.

## Export

- A strip of the frames on the left, the frame clicked large on the right. A click only shows a frame; its box
  says whether it is exported. Arrow keys go through the frames, Space ticks the one shown.
- The large picture comes in steps: the small picture of the strip at once, a render of 720 pixels, one as large
  as its place on the screen; a click loads the frame at full size and shows it pixel for pixel (without the
  detail settings, as every preview). `GET /api/export/preview?size=` (0: full size). The same frame in the same format
  made again (the window shown again) does not go soft first; a tick changes the line under the picture only.
- Stop, under the bar (`POST /api/export/stop`, issue 47): the export ends at its next step (a block of rows, a piece of the dust repair, a
  file). Files that are whole stay, what was begun is removed. The bar and Stop are of the export that runs, also when another
  scan was opened meanwhile (`exports.at_work`).
- An export never writes over an earlier one: with `frame-1.tif` in the folder the next is `frame-1-v2.tif`, then `-v3`
  (`Exports.unused`, 2026-12-24).
- The panel is three steps: the frames, the formats (each with its options), Export.
- **The folder is asked for** at the first Export of a film, also from Edit: a folder the person chooses, or Export in the folder of the scan.
  The answer is kept for that film alone, for all its scans (`export_to` in `editor.json`, keyed by the scan the film began with, `film_of` of
  `GET /api/scan`; the last 60 films); Change… asks again, and so does a folder that is gone. Up to 0.3.6 every format had a folder of its own
  for all films; those are forgotten. A folder of an earlier film is never used by itself. All formats go into the one folder; formats
  whose files would be called alike get a folder each in it.
- **OptiSave** (TIFF): a frame is written no larger than its detail needs. `Scan.optisave` takes the frame's
  measured sharpness (`optiscan/picture/sharpness.py`, the sharper of the two axes), keeps 15 % above it, never
  goes below a quarter of the size and leaves a frame at full size when under 10 % of its side would be saved or
  when the sharpness could not be measured. The file's dpi tag follows. The three numbers were chosen, not found
  by comparing pictures.
- **DNG** (`optiscan/core/dng.py`, the format of a first start) holds one of two things, chosen under the format; As scanned until Finished is
  chosen (`Exports.dng_holds`; `"holds"` of `POST /api/export`: `developed` or `scan`).
- DNG, **Finished** (since 2026-12-31): the picture of the ProPhoto TIFF, with colour, tone, detail work and dust repair in it, as linear 16-bit
  light. Lightroom knows nothing of our notes and showed the negative of every DNG before. The file brings a camera profile of its own that
  leaves the picture as it is, and settings of Camera Raw without sharpening and noise reduction, which it adds to raw files otherwise.
  Its controls start from there: what the picture has lost in the lights or the dark is not in the file any more, that needs the scan. Tried on one
  frame of a Frontier SP-500 only, opened with Camera Raw of Photoshop 28.1 and compared with the TIFF: 1 of 255 apart on average, up to some 2 %
  more blue in the lightest places, which is Adobe's own way with the lights. **Not checked**: a frame of an OpticFilm, Lightroom's own window
  (the same raw engine), Capture One.
- DNG, **As scanned**: the frame as the scanner read it, linear 16 bit, still
  a negative, turned and mirrored as the export puts it; a small positive as the file's preview; inside, as XMP
  and as DNGPrivateData, the editor's settings of the frame and the numbers of the film, and the film's name (above). No dust repair and no
  detail work: nothing is developed. The colour matrix is that of sRGB (the scanner has no characterisation).
  A file made this way passes `exiftool -validate` and is read as a DNG by macOS; Camera Raw opens it and shows the negative.
  The editor cannot open a DNG yet.
- **TIFF Pack** (`optiscan/core/tiffpack.py`, `app/scans/pack.py`, since 2026-12-29): the finished picture with the scan it was
  made of in one file, see below.
- The Dust window stands before Export again, for trials of the repair.

### TIFF Pack

One frame in one file, `Export/tiff-pack/frame-06.tiffpack.tif`. Any program that opens a TIFF shows the finished picture. Open a scan… ›
TIFF Pack… (`POST /api/open-pack`) opens it again: a new scan of that one frame, `<scan>-frame-06`, is made in the scans folder with
its settings and dust marks, and colour, crop and dust can be redone. Opened twice it is made twice, so no work is written over.

Layout 1:

| Image | What it is |
|---|---|
| the first | The picture as the 16-bit sRGB TIFF of the export has it: colour, crop, turn, dust repair, detail, with its profile. No OptiSave. |
| `data` | The scanner's samples, 16 bit RGB, linear, still a negative, the whole width of the line, neither mirrored nor turned. Of a scan made frame by frame the whole shot, of a strip the frame with 2 mm of film before and after it, 40 mm at least. |
| `infrared` | The infrared picture, 16 bit. Left out where the scan has none; the notes then say `"infrared": false`. |
| `dust` | 8 bit, 255 where the repair painted. Where nothing was repaired the marks are drawn; `"dust": {"layer"}` in the notes says `repaired`, `marks` or `none`. |
| `streaks` | A strip scanner's only: one line of 32-bit numbers, what each sensor pixel is multiplied with against streaks (NaN: a bad column). They are measured on the whole pass, which one frame does not show. |

- `data`, `infrared` and `dust` share one grid: a pixel is the same place of the film in each. In a `pass.raw` red and green lag behind
  blue by some lines; in the pack the colours are brought together. No sample is changed by that.
- The inner images hang from the first by the tag SubIFDs (330), in the order the notes give (`"inside"`). NewSubFileType is 0: they
  are no smaller copies.
- The notes are JSON in the XMP packet of the first image, `optiscan:Settings`, the namespace of the DNG. `"tiff_pack"` is the number of
  the layout; then program, scan, frame, scanner, model, dpi, the film with its numbers, the window of the picture in the data,
  mirror, all settings of the frame, exposure, the dust marks, and the number the repair draws its grain from (without it the
  repaired places came out with other grain). No serial number.
- **Deflate, not LZW** (Compression 8, horizontal predictor). The data of a Frontier SP-500 frame, 191 MB as they are, came to 106 MB with
  deflate and to 125 with LZW (113 without the predictor), and Python's standard library writes no LZW. The price: TIFF 6.0 does not
  name deflate, and `exiftool -validate` gives one warning for it. `exiftool`, `tiffinfo` and macOS (`sips`) read the file.
- A file with another layout number is refused by its number. So are one without notes, one whose inner images another program changed or took
  out, and one cut short. What the notes say is checked: a name in them makes no folder outside the scans folder.
- Size on 2026-12-29: a frame of an OpticFilm 135 at 3600 dpi 233 MB. Two to four seconds to write, two to open (M3).
- Tried on one frame each of a 135, a 135i and an 8200i, from stored scans: the data are the samples of the pass bit for bit, and the picture exported again
  from the opened pack is the one in it.
- **Not checked**: Lightroom, Photoshop, Capture One and any raw converter; Windows and Linux; whether a program that saves the file
  again keeps the inner images and the notes (OptiScan refuses such a file when they are gone).

## Dust: the window

- `dust.html` is a page of its own in a frame of the editor. Since 2026-12-22 it stays loaded: shown again it has the
  frame, the marks and the view as they were (`dustShown`, asked by `tabs.js`); it opens a frame anew only when another
  one is chosen or this one is developed otherwise since, and loads anew only for another scan. Before, every visit
  fetched the developed frame again (12 MB, 2 s).
- **Erase mark** (until 2026-12-30 "Erase") rubs out marks, never the picture; a line under the tools says what the chosen one does. "Area" is
  gone: it said that a part had been looked through, for the samples of a dust finder that is no longer there. Neither the finding, the
  repair nor the export used it. The pieces passed in Mark are still remembered, as a tick after their number (`checked`).
- **Remove object** (2026-12-30, asked for by the author): paint over a large thing or a large fault, or draw a line round it, and press Remove. It is a
  mark of a third kind (`"kind": "object"`, `"loop"` for a line drawn round), so it is saved, taken back, turned, cut and exported
  like the others; the infrared never takes it away. All that is painted is replaced (`dust.take_out`), after the dust: the place is filled by the model in a
  picture made so small that the hole is a quarter of what the model sees, and the grain and the fine detail the small picture lacks are laid
  back from the clear film round it. More than a third of the frame is refused, and then an export leaves the dust of that
  frame in too and says so. A line drawn round has to come back to where it began. Undo, or a click with Erase mark on its outline, brings the thing back.
  - The export writes the frame without the thing; a DNG as scanned and the picture in Edit keep it, as they keep the dust.
  - Tried 2026-12-30 on four frames of a Frontier SP-500 only, places of 220 to 3200 pixels, 0.5 to 2.7 s on an M3: very good on sky, walls and paving, good before
    a pattern, soft in 1000 pixels of leaves, and a van in front of cars leaves smeared cars. **Not tried**: a scan of an OpticFilm, black and white, slides.
  - Up to 0.3.6 the program does not know such marks: it drops them when it saves the frame.
- A repair goes on while another window is shown, and its bar is found again. Stop (in the place of Repair while it runs) ends
  it after the piece in work: the frame stays as it was, and the pieces already made are kept for the next Repair.
- A repair that ends leaves the view as the person has it (since 2026-12-29; before, it went over to Check). In Whole and Mark the
  frame is shown repaired, its repaired marks out of the way, until a view is chosen (`fresh` in the page); Check stays a button.
- Repair this piece (P, in Mark and Check, since 2026-12-31, asked for by the author; POST `/api/dust/repair/N` with `{"box": [x0, y0, x1, y1]}`)
  repairs the marks that reach into the piece on the screen, and keeps the pieces repaired before (`Marks.in_piece`). The record of a
  repair names its marks ("each"), the page is told which of the marks of now those are ("which") and shows the others as marks still.
  Such a frame is not "repaired": it waits for All frames, and the export repairs all of its marks, as before.
- All frames (beside Repair, since 2026-12-26; `Marks.repair_all`, POST `/api/dust/repair`) repairs every frame that waits for it, one
  after another: marks that are not repaired as they are now, or an infrared picture nobody has looked through yet (its marks are
  put in first, by the same rule as when the frame is opened; not for black and white film). The frame's own Repair is what runs,
  so the result is the same. A frame that fails is named at the end with the reason and the others go on; Stop ends the run and
  leaves what is repaired. Other frames can be opened, marked and checked meanwhile; the cut cannot change until it ends. The
  count on a card turns green when the repair is of the marks of now. Tried 2026-12-26 on a copy of a six-frame 3600 dpi pass with
  a drawn infrared picture, on an M3: 13.5 s for the strip (5 frames of 80 to 200 marks, one without any). Not tried on a scan of
  an owner. Each repaired frame leaves about 210 MB in `OptiScan data/dust-marks` (`frame-N.npy`, `repaired-N.tif`), as before.
- The model of the repair is `lama_lean.onnx`, made from `lama_fp32.onnx` by `packaging/lean_lama.py` (needs `onnx`; without the file
  the original is taken, on the processor). On a Mac with an Apple chip it runs on the graphics chip (`session_of` in
  `app/scans/dust.py`), small places sixteen in one picture (`together`). Measured 2026-12-25 on an M3 only: 0.56 to 0.8 s a piece, 2.8 s
  on the processor, 4 s the original; the values the same within 0.002 of 255.
  On Windows it runs on the graphics chip through DirectML, where the package `onnxruntime-directml` is installed in place of
  `onnxruntime` (the release build has it; both are the same module, so never the two together). Measured 2026-12-25 on a Ryzen
  laptop with a Radeon 890M only: 0.18 s a piece, 0.84 s on the processor. When DirectML is missing or does not take the model,
  or fails in the middle of a repair, the processor goes on from that piece (`without_directml`), and the log says why.
  "Use the graphics card" in Settings › General switches both off (`graphics` in editor.json, `graphics_chosen`; the model is loaded
  anew when it was changed). The row is shown only where there is a chip the model can use (`/api/graphics`).
  The model works ahead on a thread of its own (`in_turn`, `AHEAD` pieces) while the even places are filled and the grain of the
  pieces before is made; the grain is drawn in the same order, so the picture is the same.
- The marks go with the film when a frame is cut anew, also into two frames or one (`Marks.follow` in `app/scans/dust.py`). Those
  outside every frame wait in marks.json and come back when a frame reaches them; the infrared picture is looked through only
  where it was not before. Frames added to the scan take them along, and nothing of the old pass comes into a frame scanned again
  (`joins.carry_settings`).
- A line along the whole frame that the sensor drew, not the film, is taken out of a copy of the infrared before dust is looked
  for (`picture.infrared.sensor_columns`, since 2026-12-26): dirt or a pixel gone bad after the white lines were taken. The frame
  is compared in 8 pieces; a fault is at least 2.5 % dark, or twice as noisy as its neighbours, in the same pixels in each of
  them. Ten real frames (135i, 8200i) have none, their scratch along the strip stays marked, and of 420 faults put into
  them 412 were found. Before, 5 % of dark made a scratch of the whole length.
- Small dust, too pale in the soft infrared for its levels, gets a second look (`picture.infrared._faint_specks`, since 2026-12-27): a small
  spot dark in all three colours is marked when the infrared shows there what a speck would. On 13 real frames it added 40 to 130 %
  to the marks, about 1.6 % of them false. Not on scans coarser than 1800 dpi. Marks put in before stay as they are: Redo from infrared asks
  again. See "A second look for small dust" in `docs/protocol.md`.
- Black and white film gets no infrared pass (`scanner.infrared_wanted`, since 2026-12-26), after an 8200i's preview neither, and
  a 135i's calibration takes no white lines for it. Colour chosen after such a preview: the scan says that the preview is to be
  made again.
- What is replaced under a mark (`dust.defects`): for a mark made by hand, whatever differs most from the film around, lighter
  or darker, and the whole brush where nothing stands out. For a mark from the infrared picture (`"ir"`), only the side dust
  lies on (lighter in the picture of a negative, darker in a slide). Where nothing stands out there, the other side is taken for a damage of the emulsion only (`dust.damage`,
  since 2026-12-26, issue 39): `DAMAGE` = 4 times what the film around differs, and not at the rim of a dot. By a threshold alone
  (0.08) 169 of 6343 marks of nine owners' frames took that side, nearly all of them picture; by this rule 18, all damage. The
  marks that changed nothing are counted (`idle`), and the page says how many. Measured
  2026-12-24 on a 3600 dpi frame (754 marks: 145,013 -> 136,154 pixels replaced, no speck left beside a repainted bar) and on an
  owner's 1800 dpi frame (1259 marks: 359,558 -> 217,106, pieces for the model 85 -> 69).
- A place on even film is filled without the model (`dust.fill_even`, since 2026-12-24). Every connected place of what is
  to be replaced is judged by a ring around it (`on_even_film`): the level there, smoothed over 5 pixels, uneven by at most
  `EVEN` = 2 times the fine grain, and the place no wider than `WIDE` = 32 pixels. Such a place gets a membrane, the smoothest
  surface through the film at its rim (`membrane`), and grain made up as the film's is: its clumps of 3 to 7 and 7 to 15 pixels
  and the way its colours go together are measured once a frame on its evenest patches (`film_grain`, `film_noise`). The rest
  goes to the model as before, which is still shown the film as it was: all that is marked in a piece is hidden from it.
  Measured on 1519 places hidden on clean film of two real frames (error against the truth, 5x5 mean, of 255): 3600 dpi 5.10
  against 5.62 with the model everywhere, 1800 dpi 6.22 against 6.28; at `EVEN` 3 single places lose up to 15. Pieces for the
  model on the 3600 dpi frame 117 -> 59; on an owner's 1800 dpi frame 69 -> 63 (its places on picture are spread over the
  frame). `EVEN = 0` sends every place to the model.
- Thousands of small places are worked on in stacks, boxes of one size side by side in one array (`in_stacks`, `STACK`): the marks
  (`defects`), the judging of the places, their fill and grain. numpy takes as long to begin as to do a box of 60 pixels. Written
  2026-12-25 after tsaijack's frame with 17,700 marks, which 0.3.0 made slower than before (issue 32). A 3600 dpi frame with 17,000
  painted specks on an M3: 43 s before, 29 s after; the model's own part is the same. 764 marks: 4.5 and 3.3 s, the model loaded and the
  Mac on mains power. Every value is the same as before (`tests/editor/test_dust.py`, Stacks).
- The record of a repair names its marks (`repaired.of`, the key of the patch), and the page is told whether they are the marks
  of now (`current`); it keeps the very marks a repair was made of, not their count. The page sends one saving at a time, of a
  frame only its last change, and Repair waits for it.
- What the model gave is remembered by what the model sees (`Marks.remembered`: the hidden pixels are no part of the key, the
  model gives the same answer whatever lies there), and written every `KEEP_EVERY` pieces. A kept patch is given without
  waiting for the repair of another frame (`Marks.patch`).
- Keys go by the letter where the layout has Latin letters and by the place of the key otherwise (`keyOf` in `dust.html`).
- `infrared.raw` of a scan stays when frames are added to it without infrared. The lines of those frames are 65535, clear
  film: no marks come from them.

## What the browser keeps

The addresses of the small pictures (`thumb.jpg`, `strip.jpg`) carry `v`, which changes with what the picture is made
from; with it the server lets the browser keep them for an hour (`server.kept`), without it they are asked for anew.

## The column of Scan, and Edit without a strip

The column shows the film as it lies, like the large picture beside it: no frame is turned there (the author, 2026-12-31; from
2026-12-27 until then every frame was drawn upright in its place). The way up of a frame is seen in Cut, Edit and Export. Edit has no
strip: the frames are along the bottom.

## The keys

- `settings.js` holds the list (`action`), `keys.js` the actions that work in every window, `scanner.js` those of the scanner, `main.js` those of
  Edit. What a person sees of them: `docs/keypad.md`.
- Scan (`scanview.js`) and Dust (`dust.html`) have plain keys of their own, which come first. A key the person gave to an action in the settings goes
  before them (`chosenKey`, `optiscanKey`); in Dust only the actions marked `everywhere` are asked, as the others are not seen there.
- The picture is moved by the event `optiscan:view`, which the view of the window shown answers.
- The keys of Preview and Scan never stop a pass, unlike the page's buttons: a pad key pressed twice would end a scan of minutes.

## Report a Problem, and the log

- The zip (`support.report`) holds report.txt (the program, the system, what the scanner said last, what is in the zip and how
  many files stayed out), the log of this run and the one before, and of `135i-logs`, `8200i-logs` and `8300i-logs` in the scans
  folder the logs, reports and calibration lines, the newest 40 MB and 16 MB of them before packing. No picture goes in;
  the home folder and the account's name are taken out. Nothing is sent: the person attaches the file.
- Pressed, it first shows what the zip will hold; the zip is written after "Make the report" only.
- The log has every scanner job asked for with its options, one refused because the scanner is busy, and the errors of the page
  (`POST /api/page-error`; the page sends at most 6 a minute, the server takes 20; the Dust window's own are not sent).
- The journal of actions (`app/system/actions.py`, `app/static/shared/actions.js`, 2026-12-27) is off until switched on in General ("journal" in
  editor.json; the server takes nothing without it). actions.jsonl beside the log, 2 MB at most: ids of controls, values of
  checkboxes, sliders and the lists the page itself comes with, keys outside fields, tabs, windows, hints rested on. No text of a button, nothing
  typed; an option added later (a scan) is told by its place, and the server drops what is not a plain name. It goes into the zip only
  while its box in the report's window is ticked (it is, when a journal is there). `tools/practice/journal.py <actions.jsonl>` reads it.

## A notification at the end, and a preview named as one

- "Notify when a scan or repair ends" (`notify` in editor.json, off until switched on; issue 33): the station's worker and the
  dust repair call `scanner.notify_end` when they are done. Told are a preview or a scan (the job "scan") and a repair, "All frames" once
  at its end, with the words of the page or the error; not what took under 20 s (`desktop.NOTIFY_AFTER`), nor what was stopped.
  A Mac shows it through `osascript`, so under Script Editor's name: one of our own needs `UNUserNotificationCenter` and, as far as
  sipkewoudstra found, a signed bundle. Linux: `notify-send`. Windows: nothing, and the switch is not shown.
- `Scan.only_preview` (issue 35) says whether the open scan is only a preview: a pass at 300 dpi or, of a scanner fed by hand, one whose
  scan.json lists no frames. Edit, Dust and Export then show a line; no window is locked.
- Corrections and turns (edit.json, turns.json) made on a preview go into the first scan of each frame when the passes are put
  together (`joins.carry_from_preview`): of the preview of the frames if there is one, else of the preview they were found on. The
  frames are matched by where they lie, because the Cut table may have taken one out. A frame the scan had already keeps its own
  (`carry_settings`); a scan at another resolution begins with those of the preview again. A preview of the frames takes those of the
  preview it is laid over; a new preview of the whole strip begins without. The windows an edit was made in are kept beside it in the
  preview's edit.json (`Scan.put_settings`): a slide film is searched otherwise than the plan does. Where they are not known for a slide
  film, nothing goes over. Of a scanner fed by hand the corrections go
  with the first scan after the preview, when the holder still stands where it stood for it (`editor8200i.stands`). Dust marks stay behind: they
  are of the pixels of the preview. What is set after the passes were put together is not taken.

## Without a scanner

`python app/server.py --simulate <pass.raw>` plays a stored pass of a 135. `--simulate-model 135i`, `8200i` or `8300i` plays it as
that model (`app/scanning/simulated.py`): with its stages and resolutions, a frame at a time where the holder is pushed by hand, and
the infrared light. For a Preview that finds frames a 135 and a 135i also need `--simulate-preview` with a pass at 300 dpi:
[how-to.md](how-to.md#run-the-editor-without-a-scanner) has the whole command and how to make both files.

`local/appbuild/venv/bin/python tools/practice/practice.py` opens the application's own window on such a scanner with passes of some
4 seconds (`--seconds`, `--model`), to try the whole interface (2026-12-27). Its scans are in `local/practice`, apart from the person's
own. It keeps a journal of the run there: presses (of disabled buttons too), choices, keys, hints read, messages, refusals, and the
person's notes (the Note button, `tools/practice/note.js`); `python3 tools/practice/journal.py` reads the newest. The actions are told by the
application's own journal, here on from the start.

## The memory

`app/system/memory.py`, 2026-12-25. Looked for leaks first: of a 7200 dpi scan opened, exported and closed again 20 MB stay alive in
Python and numpy (tracemalloc), the same after the second time, so nothing leaks. What grew was the footprint, 2 to 7 GB: macOS's
allocator keeps large freed blocks for the next asking. `malloc_zone_pressure_relief` gives nothing back, and `MallocLargeCache=0`
in the environment does, but every step then takes the memory anew (a frame's export 2.5 s instead of 1.7 s). 256 small blocks taken
and freed push the large ones out of the allocator's queue (5.1 GB to 18 MB in 0.1 s): `hand_back`.

- `Keeper.look`, once a second: hands back when the program has rested for three looks, or at once when it is over the
  limit; then lets go what can be made again: the crops and frames kept of the open scan, the pictures of a repair's pieces, the models.
- Not only over the limit since 2026-12-29 (half of 48 GB was never reached): a frame nobody has asked for in two minutes goes out of
  memory (`Scan.let_go`, `openscan.RESTS`; 37 MB each at 3900 dpi, a roll of 36 frames 1.3 GB), and at the end of an export every frame but
  the one Edit shows. Its small pictures stay (`openscan.SMALL`, 2 MB a frame): it is on the screen at once and sharp when its density was
  made again from the scan's cache (0.1 s or more). Nothing on the disk goes.
- The model (1 GB, 2.5 s to load) stays between repairs. It goes after 10 minutes without one, or after 20 s when the
  program is over its limit or an export has ended since (`dust.let_lama_go`, `lama_done`). The model that turns the frames goes after a minute.
- Measured 2026-12-29 on an M4 Pro with 48 GB, a roll of 36 frames of an SP-500 at 3901 dpi: all looked at in Edit, three repaired in
  Dust, all exported as JPEG. At rest after the export 2.7 GB before this and 0.25 GB with it; the export took the same time
  (99 and 98 s) and the same at its peak (4.7 GB). A frame looked at again: on the screen in 0.004 s, sharp after 0.7 s (0.02 s before).
- `openscan.workers` and `threads.in_order` do less side by side when there is little room. The result is the same.
- The limit is `memory` in editor.json, in GB: 2 to the computer's memory, half of it when nothing is chosen. `/api/memory` says what
  the program takes now. It is an aim: with 3 GB the scans at 3600 dpi stayed under it (peak 3.0), one frame of 7200 dpi
  took 5 GB for a moment and the strip of six opened in 31 s instead of 19 to 27. The window's page is another process and not counted.
- App Nap: macOS runs a program whose window is covered at the lowest priority; a repair took 26 s instead of 9 there.
  `desktop.no_nap` asks it not to: 9 to 14 s in the built app, covered or not.

## The look and the settings

- Every colour of the page is a variable of `app/static/shared/look.css`. Two looks: `mac` (the one a page has when nothing
  is chosen: neutral greys, the windows as one switch of segments, the NordicLab yellow for what is chosen and for
  the button to press next) and `contrast` (High Contrast: black and yellow, square corners). The picture lies on a
  middle grey without a tint in both. The choice is "Look" in the settings window and two items of the Mac app's
  Settings menu; it is kept in editor.json (`look`) and the server writes it into `<html data-look>` of the page.
- The person's choices (editor.json) come inside the page (`#prefs`), and no module of the page may have an `await`
  outside a function: WebKit before Safari 27 (bug 242740) starts some of the scripts that import such a module before it
  is ready. Up to 0.1.3 and `trial-3` `prefs.js` had one; on an owner's macOS 26.7 the page stayed at "Loading..." and
  showed neither the preview nor the scan (issue 3, 2026-12-22). It does not happen on macOS 27, where this was looked for.
- The five windows are numbered folder tabs over a yellow edge, the open one yellow and taller (2026-12-30; small grey segments before, which
  were overlooked). The height of the bar is `--top` in `style.css`: 50 pixels, 44 in a low window.
- With no scan open Cut and Edit show no tools but "No scan is open" with **Scan a film** and **Open a scan…** (`#no-scan`,
  the class `no-scan` of `#app`), and Dust says the same in a line. Before 2026-12-30 the tools stood there and every press of
  one was a page error. Until the first frame of a scan is there (class `empty`) they are dim and take no click.
- A scan opened from the list, a folder or a TIFF Pack puts a card in the middle of every window at once (`#opening`, `opening.js`): the
  scan's name, a bar, and what is being done ("Developing frame 13 of 25"). It stays while the page loads anew and goes when the first frame is on the
  screen. The first opening of a scan of 25 frames, a roll from an SP-500, took 13 s, the next ones about one (2026-12-30; only the line at the top
  said so before).
- On the Cut table nothing is laid over a picture: the chosen frame has a yellow outline, boxes that overlap a red dashed one (until
  2026-12-30 they were also tinted).
- The loupe of the Cut table is as sharp at the edge of a frame as in its middle; beyond the edge it is grey. The table opens on the chosen frame
  (until 2026-12-30 always on the first).
- **Highlights** and **Shadows** (2026-12-30) print the light or the dark places of a frame darker or lighter and leave the rest, as burning in and
  dodging do under an enlarger (`optiscan/picture/lights.py`, the shader in `gl.js`). To the left Highlights bring back what the scan has in a sky or a
  white wall. A print draws its lights together: on 25 frames of a Frontier SP-500 0.2 to 0.4 of density there lay within 0.05 of the scale. Brightness parted
  them but darkened the whole frame, and the Highs of the tones only made them grey. The colour of a place stays. How light it is round a place is
  measured on the frame at 320 pixels, up to its edges (`GET /api/frame/<n>/lights`), one map for the screen, the small pictures and the file. Far to the left a
  narrow rim can show along hard edges. Reset brightness takes both back. They are not learned from the exports. At 0 every picture is as it was.
  Tried on frames of the SP-500 only, on no scan of an OpticFilm yet, and on no slide.
- A slider of Detail that is moved shows its work at once, at full size (Preview goes to 100 %); the button of the whole frame, 25 % and 50 % go back. Before
  2026-12-30 it changed only the file until Preview was pressed, which looked like a slider that does nothing.
- A line at the right end of the top bar (`#busy`) says when the page or a scan is loading. After a change of the cut the other
  windows read the frames again in place; so they do when a scan ends or the side of the film is changed, unless Cut or
  Dust is on the screen. The page still loads anew when another scan is opened from the list.
- While the server opens the other scan the page still shows the frames of the old one, dimmed, and takes no correction
  (`apart` in main.js, from "optiscan:opening" until the first new frame): it would be written to the new scan's frame of
  the same number. A save names the scan it was made on (`?scan=`), and the server refuses one of another scan (409).
