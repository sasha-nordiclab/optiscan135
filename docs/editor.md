# The editor: notes on what its parts do

Short notes on parts of the editor (`app/`) that are not obvious from the page. What the scanner does is in
`docs/protocol.md`; what is still to try is in `docs/plan.md`. Written 2026-12-12; "tried" says where.

## Scan: the live strip while a frame is passed several times (OptiScan)

Every pass of a frame is shown by itself as it comes: the rows of a later pass take the place of the rows of the
pass before (`Station._over` in `app/scanner.py`, fetched by the page through `strip_changes`), as the sensor gave
them and not scaled by the exposure. The line of the sensor follows the pass that runs; in a backward pass it
goes from the far end of the frame down. At 3600 dpi the later passes run back and forth
(`framescan.there_and_back`), see "There and back in the editor" in `docs/protocol.md`. Tried in the simulation.

## Cut table: frames put upright

`app/orient.py` asks a model (`local/models/orientation_model_v2_0.9882.onnx`, onnxruntime) how many quarter turns a
frame is turned. The frame is asked about in all four positions; the turn is taken when the four answers agree
and their mean probability is at least `SURE`.

- When a scan opens, every frame nobody has turned yet is asked once and turned (`Scan.turn_new`); who turned a
  frame last is kept in `turns.json` of the scan ("auto" or "hand"). A frame turned by hand is never turned
  again; an unsure frame is asked again at the next opening.
- The button Auto of the cut table does the same for every frame not turned by hand and says what it did; Undo
  puts the turns back.
- Without the model or onnxruntime (the Mac app as it is built now) only the button works, by a guess from the
  sky, which decides few frames.
- Tried on the stored scans, 2026-12-12: 24 frames (the same six pictures in four scans, two of them turned a
  quarter left, two a quarter right), all upright, every answer near 0.92. One film is not enough to set `SURE`.

## Export

- A strip of the frames on the left, the frame clicked large on the right. A click only shows a frame; its box
  says whether it is exported. Arrow keys go through the frames, Space ticks the one shown.
- The large picture comes in steps: the small picture of the strip at once, a render of 720 pixels, one as large
  as its place on the screen; a click loads the frame at full size and shows it pixel for pixel (without the
  detail settings, as every preview). `GET /api/export/preview?size=` (0: full size).
- The panel is three steps: the frames, the formats (each with its folder and options), Export.
- **OptiSave** (TIFF): a frame is written no larger than its detail needs. `Scan.optisave` takes the frame's
  measured sharpness (`optiscan/picture/sharpness.py`, the sharper of the two axes), keeps 15 % above it, never
  goes below a quarter of the size and leaves a frame at full size when under 10 % of its side would be saved or
  when the sharpness could not be measured. The file's dpi tag follows. The three numbers were chosen, not found
  by comparing pictures.
- **DNG** (`optiscan/dng.py`, the format of a first start): the frame as the scanner read it, linear 16 bit, still
  a negative, turned and mirrored as the export puts it; a small positive as the file's preview; inside, as XMP
  and as DNGPrivateData, the editor's settings of the frame and the numbers of the film. No dust repair and no
  detail work: nothing is developed. The colour matrix is that of sRGB (the scanner has no characterisation).
  A file made this way passes `exiftool -validate` and is read as a DNG by macOS; it was not opened in a raw
  converter, and the editor cannot open one yet.
- The Dust window stands before Export again, for trials of the repair.
