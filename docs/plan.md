# Plan

What comes next, in the order the author gave on 2026-12-12. Each item says what "done" is. Facts about the scanner
go to `docs/protocol.md` once they are measured; this file only lists the work.

## 1. Try on the scanner what was written without it

Everything here was written and tested on the model scanner or in the simulation only. Each trial needs the author's
agreement at the scanner, as every scanner command does.

- **OptiScan there and back** (`framescan.there_and_back`, "There and back in the editor" in `docs/protocol.md`).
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
  sizes it picks looked at by eye against the full-size TIFF), DNG opened in the raw converters the author uses.
- Left from before (CLAUDE.md, "Не запускалось на сканере"): `scan --dpi` 600 to 1800, `scan --strip`, Eject in the
  editor without waiting for the chip and the load after it, the question New strip / Same film, moves above 80 %.

## 2. The edits

Every control of the Edit window gone through on real frames of more than one film: colour, tone, curves, detail,
black and white film, the turn, the cut. Done when: each control does what its tip says in the page and in the
exported file (TIFF, JPEG, Instagram), and what is wrong is listed with the frame it was seen on.

## 3. Dust removal

- **Without infrared** (what there is: marks by hand, Find dust with the trained scorer, the LaMa repair laid into
  every export). The Dust window is shown again for trials. Done when: on frames of more than one film the finder's
  hits and misses are counted against marks made by hand, the repair is judged frame by frame, and the window
  either stays or is put away again with the reason written down.
- **With infrared** (the 135i only, by the author's decision; there is no 135i at hand). Written: the infrared mode
  of the vendor's driver read ("How the 135i scans infrared"), the mask of defects from an infrared pass
  (`optiscan/picture/infrared.py`, made-up data only). To write: the infrared pass for the 135i behind the model
  check; the scale and place of the infrared picture from the first calibration holes of the holder; the mask's
  places turned into marks of the Dust window; block-wise work on a whole pass (the module holds it in memory).
  Done when a 135i has made an infrared pass and the repair from its mask is judged on real frames.

## 4. Ready for publication

- **Tracking errors**: a log file of the editor and of the Mac app (what was asked of the scanner, what stopped and
  why, tracebacks), a way to send it (a button that shows the file, an issue template that asks for it), the
  version and the commit in the log and in the page. Nothing is sent anywhere without the person doing it.
- **The models**: the turn model, the dust finder and LaMa lie in `local/models`, which is not in the repository,
  and the Mac app is built without them and without onnxruntime, so there the frames are turned by the guess from
  the sky only and nothing is repaired. Decide where the models come from (their licences, a download at first
  use or files in the app) and build the app with them.
- **The repository**: README brought up to what the editor does now; the licences of everything shipped; the
  install from a clean machine tried; a release with the app attached; issue templates; continuous tests.
- **What a stranger meets first**: a first start without a scanner, the messages when the scanner or QuickScan
  Plus is in the way, a scanner that is not a 135.
