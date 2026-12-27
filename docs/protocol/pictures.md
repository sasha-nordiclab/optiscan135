# What the pictures hold

Sharpness, grain, colour patches and dust measured on scans made with this driver, and against the vendor's program.

Part of the [protocol notes](../protocol.md); the marks in square brackets that say where a statement comes from
are explained there.

## Sharpness from a blade (written 2026-12-07, run once that day)

What the passes of 2026-12-07 say already (`local/scans/`, measured offline).
**[hw]**

- Over open light the noise is white: neighbouring pixels and neighbouring
  lines are unrelated (correlation 0.00 to 0.01), so the chip smooths nothing.
- On film (pass with twice the exposure, the flattest quarter of 256 x 256
  tiles of all six windows, green) the grain stands above that noise up to
  0.27 cycles per pixel (38 line pairs per mm), is a tenth of it at 0.4 and
  gone at 0.42 (60 line pairs per mm), the same along and across the holder.
  A 3600 dpi pass holds up to 0.5. So above about 3000 dpi the pass holds
  noise alone, and half of all the noise power lies there. Whether the limit
  is the scanner's lens or the film's own softness this does not say.
- The channels lie 0.24 lines (red against blue) and 0.10 pixels apart after
  the shift by 24 and 12 lines.
- The bars of the holder read 590 to 730 over open light and with film alike,
  the covered pixels about 2050; next to the edge of a window the bar reads
  0.7 to 1.3 % of open light 20 to 40 lines in.

The trial that tells the scanner from the film: a razor blade in the holder
in place of film, lying flat where the film lies, turned 2 to 25 degrees off
the holder's axis, and `scan --open-light --exposure 1` (the pass over an
empty holder that has been run, 203 s); for the other direction a second
blade in another window turned a quarter turn, or the end of the first if it
lies inside a window. Then `python3 tools/passes/edge.py <directory>/pass.raw`: the
slanted edge of ISO 12233, per direction and channel the rise of the step,
the MTF, the light that reaches under the blade near the edge and the level
far under it (no light at all: the black level of a pass), and the MTF50
window by window and for both halves of the line (focus over the holder).
Checked on a drawn pass only: blurs of 1.2 and 1.5 pixels come back as MTF50
0.158 and 0.126 for 0.156 and 0.125. The blade must not stand above the
holder or be able to slide: the holder is drawn in by the motor.

### The blade on the scanner (2026-12-07 20:13)

A double-edged razor blade in the film channel under window 1, its long
edges 10 to 15 degrees off the direction of the holder, its lower end past
the bar into window 2; nothing held it but the holder. `scan --open-light
--exposure 1` after `start` and `load`: 36219 lines, the pass 202.8 s, the
holder back after 15.4 s, gain codes 27, 12, 22, then the quit move, 0.919 s.
`local/scans/20261207-201306`; `tools/passes/edge.py` on its `pass.raw`. **[hw]**

Edge along the holder, sharpness across (lens and sensor), 64 stretches of
256 lines, all in window 1:

| | rise 10-90 % | MTF at 1/8, 1/4, 3/8, 1/2 cycle a pixel | MTF50 | MTF10 |
|---|---|---|---|---|
| red | 3.25 px | 0.67, 0.38, 0.20, 0.10 | 0.189 (1359 dpi) | 0.508 (3656 dpi) |
| green | 2.25 px | 0.78, 0.54, 0.34, 0.18 | 0.272 (1960 dpi) | 0.597 (4302 dpi) |
| blue | 2.50 px | 0.74, 0.47, 0.28, 0.15 | 0.235 (1692 dpi) | 0.572 (4117 dpi) |

MTF50 of green in the two halves of the line: 0.279 (34 stretches) and 0.262
(30).

Edge across the holder, sharpness along (lens, sensor, the move during a
line), 2 stretches only, from an end of the blade: MTF at 1/2 cycle a pixel
0.04, 0.08, 0.09, MTF10 at 0.405, 0.473, 0.484 (2913, 3405, 3488 dpi), MTF50
0.168, 0.229, 0.207.

Light under the blade over the level far under it, per cent of open light,
at 4 to 8, 8 to 16 and 16 to 26 pixels from the edge: 1.34, 0.49, 0.13 red;
0.99, 0.38, 0.11 green; 0.97, 0.35, 0.10 blue. Far under the blade 286, 236,
239 counts with open light at 48692, 48797, 48995.

What follows:

- Across, 10 to 18 % of the contrast is left at the limit of a pass at 3600,
  and a tenth lasts to about 4100 to 4300 per inch in green and blue, 3650
  in red. Reading the sensor's second row (["Sensor speed 1 on the scanner"](sensor-rows.md#sensor-speed-1-on-the-scanner-2026-12-07-1930))
  leaves lens and pixel as they are, so 7200 across can add about a sixth to
  the resolution of green and blue and next to nothing in red, and take
  away aliasing; it cannot double anything.
- Along, the scanner is softer than across and does not reach the limit of
  3600 lines per inch, which agrees with the pass at 7200 lines per inch
  holding noise only above it. Two stretches: the numbers are rough.
- Red is the softest channel in both directions.
- The film of the passes above lost its grain at 0.42 cycles a pixel, where
  the scanner still passes a quarter to a third of the contrast across in
  green: there the film sets the limit, not the scanner.
- The blade does not lie exactly in the plane of the film, and whether it
  moved in the holder during the load was not checked; the true figures may
  be somewhat better.

## The film the other side up (2026-12-07 23:18)

The author turned the strip over in the holder: emulsion up as one looks at
the holder, which he takes to be the opposite of what the scanner expects
(where the lamp and the sensor are was not looked up). Two scans of it, each
against a scan of the same strip from before, with the same settings:

- `local/scans/20261207-231837` (`session`, exposure 2, whole pass) against
  `local/scans/20261207-182902`;
- `local/scans/20261207-flip-e3` (`prescan`, then `scan --after-pass --plan`,
  exposure 3 on all six frames, 93 s a frame) against
  `local/scans/20261207-202453`.

Both scans after the turn are of one loading of the holder. Done with a
script that is not in the repository.

How: the new frame 1 lies on the old one mirrored across the film (alike
0.95 and 0.98 at 1/16 of the size). 300 flat tiles of 256 x 256 pixels at
the same places of both (the means of the 32 x 32 blocks of a tile within
5 %), each channel divided by its mean, a Hann window, the power spectrum
summed over the tiles. A band is the frequencies along one axis with the
other below 0.06 periods a pixel. The table has the power of the scan after
the turn over that of the scan before; the scanner's noise is the same in
both (same exposure), so a ratio above 1 is the film's grain coming through
more strongly.

| periods a pixel, from | 0.05 | 0.10 | 0.15 | 0.20 | 0.25 | 0.30 | 0.35 | 0.40 | 0.45 |
|---|---|---|---|---|---|---|---|---|---|
| exposure 2, red, across | 2.9 | 12.0 | 24.7 | 21.2 | 19.9 | 15.1 | 11.1 | 7.8 | 6.0 |
| exposure 2, green, across | 1.6 | 2.8 | 5.5 | 6.1 | 6.1 | 4.6 | 3.5 | 2.8 | 2.5 |
| exposure 2, blue, across | 2.2 | 5.5 | 11.4 | 10.5 | 9.4 | 6.4 | 4.8 | 3.6 | 3.5 |
| exposure 2, red, along | 2.5 | 7.6 | 20.4 | 22.5 | 16.5 | 9.4 | 5.2 | 2.6 | 1.6 |
| exposure 2, green, along | 1.6 | 2.7 | 4.5 | 6.0 | 5.7 | 4.1 | 2.7 | 1.8 | 1.4 |
| exposure 2, blue, along | 2.0 | 4.5 | 8.5 | 9.0 | 6.6 | 4.3 | 2.7 | 1.9 | 1.5 |
| exposure 3, red, across | 1.8 | 3.8 | 9.4 | 13.8 | 16.3 | 14.0 | 10.9 | 8.1 | 6.2 |
| exposure 3, green, across | 1.2 | 1.4 | 2.0 | 2.3 | 2.9 | 2.6 | 2.5 | 2.2 | 2.2 |
| exposure 3, blue, across | 1.5 | 2.4 | 4.5 | 5.5 | 7.5 | 5.8 | 5.2 | 4.3 | 4.3 |
| exposure 3, red, along | 1.9 | 3.2 | 5.8 | 8.6 | 9.8 | 7.8 | 5.0 | 2.9 | 1.7 |
| exposure 3, green, along | 1.4 | 1.6 | 2.1 | 2.5 | 2.8 | 2.7 | 2.3 | 1.8 | 1.5 |
| exposure 3, blue, along | 1.6 | 2.4 | 3.7 | 4.9 | 5.5 | 4.7 | 3.4 | 2.4 | 1.9 |

What it says:

- The film is much sharper the other side up: the power of the grain at 0.15
  to 0.35 periods a pixel is about 2 to 6 times higher in green, 3 to 11 in blue,
  5 to 25 in red (the contrast is the square root of that). Crops of the
  same places, `local/scans/20261207-231837/flip-crops.png`, show it without
  numbers: small print can be read that could not be before.
- The channels were out of focus by different amounts: green the least, red
  the most.
- Along the holder the gain falls to 1.4 to 1.9 at the highest frequencies,
  across it stays at 2.2 to 6: the scanner is softer along the holder, as
  the blade said.
- Thin streaks along the holder show in the light places of the positive of
  the new scan; not looked into.
- Everything this document says about the grain was measured on the film as
  it lay before, out of focus: the share of the scanner's noise against the
  grain, where the grain is lost in the noise, that 7200 lines per inch add
  no detail along the holder, the comparison with the vendor's pass. None of
  it was measured again. The blade is not touched by this: it measured the
  scanner at the blade's own plane.

Turned back (2026-12-07 23:45): the author put the strip in emulsion down
again, and it was scanned as before (`local/scans/20261207-back-e3`,
`prescan`, then `scan --after-pass --plan`, exposure 3). Frame 1 of it by
the same measure, its power over that of the two scans at exposure 3 above:

| periods a pixel, from | 0.05 | 0.10 | 0.15 | 0.20 | 0.25 | 0.30 | 0.35 | 0.40 | 0.45 |
|---|---|---|---|---|---|---|---|---|---|
| over `20261207-202453` (emulsion down), red, across | 0.99 | 0.98 | 0.97 | 0.98 | 1.01 | 1.03 | 1.02 | 1.03 | 1.00 |
| green, across | 0.98 | 0.98 | 0.97 | 0.98 | 0.98 | 0.99 | 0.99 | 1.00 | 1.00 |
| blue, across | 0.98 | 0.98 | 0.97 | 0.99 | 1.03 | 1.02 | 1.00 | 1.00 | 0.99 |
| red, along | 1.05 | 1.02 | 1.00 | 0.98 | 1.02 | 0.99 | 1.01 | 1.01 | 1.02 |
| green, along | 1.04 | 1.00 | 1.01 | 1.00 | 1.01 | 1.00 | 1.00 | 1.03 | 1.04 |
| blue, along | 1.02 | 1.02 | 1.00 | 0.98 | 1.00 | 1.01 | 1.01 | 1.00 | 1.01 |
| over `20261207-flip-e3` (emulsion up), red, across | 0.54 | 0.23 | 0.09 | 0.07 | 0.06 | 0.07 | 0.09 | 0.13 | 0.16 |
| green, across | 0.83 | 0.65 | 0.46 | 0.39 | 0.32 | 0.35 | 0.39 | 0.44 | 0.44 |
| blue, across | 0.65 | 0.38 | 0.21 | 0.17 | 0.14 | 0.17 | 0.20 | 0.24 | 0.23 |
| red, along | 0.58 | 0.30 | 0.16 | 0.10 | 0.10 | 0.12 | 0.19 | 0.35 | 0.58 |
| green, along | 0.81 | 0.60 | 0.47 | 0.38 | 0.34 | 0.35 | 0.42 | 0.55 | 0.68 |
| blue, along | 0.66 | 0.41 | 0.25 | 0.19 | 0.18 | 0.21 | 0.30 | 0.43 | 0.54 |

Two loadings emulsion down, with the strip taken out and turned twice in
between, agree within 5 % at every frequency, and the loss against emulsion
up is the gain measured before, the other way round. So it is the side of
the film and not how a loading happens to lie: on this scanner a strip is
sharper emulsion up. Emulsion up was loaded once only.

Not known: why. The lens has no focusing; the turn moves the emulsion by the
thickness of the base (about 0.13 mm), and the film bows the other way, and
either may be the cause.

The pictures of a film that lies this way come out mirrored across the film.
`scan --mirror`, `session --mirror` and `frames <pass.raw> --mirror` write
the frames turned back (the rows of the picture in the opposite order,
`frames.rows`); the `.raw` files stay as scanned. Written 2026-12-07, not yet
used on the scanner; the preview of `prescan` is not mirrored.

## Against the vendor's pass of the same film (read 2026-12-07)

The recording `captures/2026-12-07-full-strip-3600` has the vendor
application's whole pass of the same strip (its exposure, gain codes 27, 12,
22, half steps, the vendor's white and black levels), as the scanner sent it,
before anything the application does to the picture. Its first frame was
compared with ours of `local/scans/20261207-repeat2` (two forward passes at
3) and `local/scans/20261207-ultra` (3 + 12). The film was taken out and put
back between the vendor's pass and ours. Done with scripts that are not in
the repository.

How: the vendor's frame lies on ours unturned, 300 lines later (after the
colour shift), within 0 to 1 pixels across; along the frame the shift wanders
by about 10 lines. Patches of 64 x 64 pixels on a grid of 96, the vendor's
patch found within 3 lines and pixels of that; the black of each scan is the
holder outside the window (vendor 719, 658, 650, ours 97, 41, 27) and is
taken off. Noise of a patch: the spread of the differences between
neighbouring pixels along and across, / 2, in per cent of the level. Per
channel the patches are split by our level into dense (3rd to 20th
percentile), middle (40th to 60th) and thin (80th to 97th), and the flattest
third of each band is kept; medians. The scanner's own noise of our pass is
the same measure of the difference of the two passes at 3, / sqrt 2; the
grain is what is left of our pass without it, and the vendor's scanner noise
is the vendor's pass without that grain.

| channel, band | vendor | ours at 3 | 3 + 3 | 3 + 12 | scanner alone: ours at 3 | scanner alone: vendor | ratio |
|---|---|---|---|---|---|---|---|
| red, dense | 2.33 | 1.56 | 1.27 | 1.55 | 1.27 | 2.15 | 1.70 |
| red, middle | 2.06 | 1.72 | 1.58 | 1.66 | 0.99 | 1.50 | 1.52 |
| red, thin | 1.63 | 1.05 | 0.86 | 1.04 | 0.84 | 1.51 | 1.79 |
| green, dense | 3.11 | 2.85 | 2.68 | 2.68 | 1.53 | 1.96 | 1.28 |
| green, middle | 2.55 | 2.25 | 2.08 | 2.19 | 1.26 | 1.76 | 1.40 |
| green, thin | 2.01 | 1.38 | 1.14 | 1.37 | 1.11 | 1.84 | 1.66 |
| blue, dense | 4.34 | 2.77 | 2.26 | 1.84 | 2.22 | 4.03 | 1.81 |
| blue, middle | 3.27 | 2.24 | 1.87 | 1.59 | 1.72 | 2.95 | 1.71 |
| blue, thin | 2.87 | 1.69 | 1.22 | 0.83 | 1.60 | 2.82 | 1.77 |

What it says:

- One pass of ours at exposure 3 has 30 to 40 % less noise from pixel to
  pixel than the vendor's in red and blue and 10 to 30 % less in green. The
  grain is the same in both, so this is less than the scanner's part alone.
- The scanner's own noise is 1.5 to 1.8 times higher in the vendor's pass
  (1.3 for green in the dense places). Three times the light gives sqrt 3 =
  1.73: the gain is the exposure and nothing else.
- The pair 3 + 12 has blue 2.4 to 3.5 times below the vendor's pass; red and
  green as one pass of ours.
- In the positive (three crops of 384 pixels, the vendor's crop brought to
  our scale with a line per channel, all three inverted with the numbers of
  our pass; `local/scans/20261207-ultra/compare-vendor/crops.png`), noise in
  1/255, red, green, blue: shadows 6.8, 10.4, 20.1 for the vendor, 4.3, 6.7,
  11.6 for ours at 3, 4.1, 6.6, 5.8 for 3 + 12; middle 5.5, 8.7, 13.3, then
  3.3, 5.3, 7.4, then 3.2, 5.2, 3.4; lights 5.1, 5.5, 6.7, then 3.1, 3.7,
  3.9, then 3.1, 3.6, 2.2. What goes is the colour speckle; the detail looks
  the same.
- Streaks along the holder are the same in both: the means over 200 lines of
  each sensor pixel in a bright flat patch spread by 0.61, 0.73, 0.82 % of
  the level in the vendor's pass and 0.51, 0.77, 0.77 % in ours (part of it
  is the picture). They show more in ours only because the noise around them
  is lower.

Not compared: sharpness (half steps against quarter steps), the pictures the
application saves (its own tone curves lie on top), other frames. One frame,
one load of the film each.

## The modes against each other and against the vendor program (2026-12-08)

One loading, every move in eighth steps, the same strip as in the vendor
program's pictures of 2026-12-07 (`~/Documents/QuickScanPlus_Doc`, outside the
repository). **[hw]**

- Run in a row without a new load: `scan --half-steps --vendor-levels
  --exposure 1 --keep` (202.8 s, holder back after 15.3 s), `scan --after-pass
  --keep` (405.6 s, 15.3 s), `scan --after-pass --keep --plan ... --exposures
  2,2,2,2,2,2 --sensor-speed 1` (six frames of 62 s), `scan --after-pass
  --plan ... --ultra --frames 1` (93.0 s at exposure 3, 372.2 s at 12), quit
  move 0.899 s. A whole pass straight after a whole pass had not been run
  before; it works. `--sensor-speed 1` without `--plan` refuses `--after-pass`.
  `local/scans/20261208-check-vendor`, `-ours`, `-wide`, `-ultra`.
- The vendor program's picture of frame 1 against our default pass, the two
  registered tile by tile (green, 187 tiles of 256 pixels; the vendor file is
  flipped, shifted by about 30 and 160 pixels and warped by up to 4 %):
  - it is softer: of the contrast of our pass it keeps 0.77 at 0.1 cycles
    per pixel, 0.52 at 0.15, 0.28 at 0.2, 0.12 at 0.25 (red and blue less);
    half the contrast is gone at about 0.15, 1800 dpi worth of detail. Our
    pass with the vendor's settings keeps 0.98, 0.96, 0.91, 0.85 against the
    default one. This is the film's side, not the vendor's processing: the
    vendor picture was taken with the strip emulsion down (the owner,
    2026-12-08), which this scanner does not have in focus, and ours of this
    day emulsion up; the loss is of the size measured between the two sides
    with our own passes (["The film the other side up"](#the-film-the-other-side-up-2026-12-07-2318): 0.54, 0.23, 0.09
    across in red). The row flip of the vendor file is the turned strip. So
    this comparison says nothing about what the vendor program does to
    sharpness; that needs its picture of a strip lying emulsion up;
  - it is not cleaner: its noise not shared with our passes is 1.3-1.5 times
    that of one of our passes below 0.1 cycles per pixel (these figures hold
    to about 30 %) and the same above 0.2, where it has almost no picture left
    (noise of the sensor is added after the lens, so the soft picture does
    not make it less);
  - red is cut off at 65535 in 4.7 % of its pixels, the clear film; our passes
    cut nothing off;
  - it is not linear in light (a concave tone curve, the slope against ours
    changes 1.4-1.9 times across the frame), its colours lie up to 3 pixels
    apart, and its lines jitter by about 1.1 pixel rms along the holder
    (ours: 0.2).
  This is one frame with almost no dense film (0.8 % below 0.3 of the base).
- Our pass with the vendor's settings against the default one (exposure 1
  against 2): the same sharpness, the same relative noise within a few per
  cent in this frame. With the vendor's levels ten neighbouring sensor pixels
  (1343-1352) read 2.5-3.5 % darker in green down the whole pass; with ours no
  streak is above 0.8 % but pixel 962 at the edge (+2.6 %), outside the frames
  (`tools/passes/stripes.py`).
- Sensor speed 1 against the default pass, frame 1, noise and grain together
  in the quietest fifth of blocks: x 0.87-0.90 in the three colours.
- Ultra (3 and 12): blue x 0.82-0.94, red and green x 1.00; 9 of 27 blocks
  matched in the join. Six more minutes a frame for that: not worth a pass of
  its own.

## Sharpness of a frame joined in the editor against one pass (measured 2026-12-12, no new scanner run)

The author's impression: a frame scanned with OptiScan looks less sharp. Checked on what the editor kept
(`~/Documents/OptiScan`; the passes themselves are removed after the join, so only joined frames against single
passes of the same frame; one-off scripts, not tools in the repo). All passes of these scans ran forward: the
installed app of 03:43 has no `there_and_back`.

- Frame 6, single pass 2.9 (`20261212-125118`) against the join of 2.9, 4.9, 10.8 (`20261212-130317`), same
  loading. Width of the holder's edges, 10 to 90 %, median over strips of 64: along the holder green 2.39 and 4.69
  lines single, 2.40 and 4.54 joined; blue 2.83 and 4.95 against 2.67 and 4.87; across 3.16 and 4.16 pixels against
  3.24 and 4.18. No difference.
- The same pair crossed with a third scan of the frame from the day before (`20261211-223234`, single pass):
  the cross-spectrum with the joined frame is not below that with the single one in any band, along or across
  (1.0 to 1.4 in the bands where the two days still agree). The power of the joined frame itself falls in green and
  blue towards the fine end (to 0.46 along, 0.76 across) while the cross-spectrum does not: what is gone is the
  scanner's noise, not the film.
- Frame 4 joined the day before (noise 0.62, 0.74, 0.51 of one pass) against a single pass of 12 December: edges
  along 3.4 to 4.0 lines joined, 4.2 to 5.5 single. Different loadings, so only: not wider.
- Not covered: a join with a backward pass. That loses a third to two thirds of the fine structure along the holder
  (["What the join keeps of the grain"](there-and-back.md#what-the-join-keeps-of-the-grain-2026-12-07)) and is what `there_and_back` will do once the app is built from the
  current code.

## Red patches on the holder beside a frame joined from several passes (seen 2026-12-12, no new scanner run)

Scan `20261212-130317`, frame 6 joined from passes at exposures 2.9, 4.9 and 10.8 (sensor speed 1, averaged). In the
stored pass the holder beyond the frame, on the side of the high pixel numbers only (pixels 4461 to 5183), holds
patches of red: short runs along the line, up to about 6100 counts in the joined data, green and blue there 20 to
60, on 2148 of the frame's 5088 lines. The other side of the frame (pixels 100 to 900) has none, and neither have
frames 1 to 5 of the same scan, taken in one pass each (their holder: red 99.9th percentile about 900).

In the pass at 10.8 red is over its ceiling in 92 to 98 % of the pixels of every line of the frame (red clips near
exposure 6). The patches are therefore read as charge of the overflowing red channel running on along the line of
the sensor, past the end of the frame. The single passes were not kept, so the long pass itself was not looked at:
this is concluded from the joined data, not seen. Not known: whether the same charge also falls inside the frame,
on pixels after a clipped run that are not clipped themselves.

What the join does about it (`optiscan/picture/merge.py`, `after_overflow`): in a longer pass, from the first run of 32
clipped pixels of a channel in a line to the end of that line, that channel is not used. Frames joined before
this keep their patches until they are scanned again. Not done: keeping the exposure of the extra passes, or of
the red channel alone (the shutter per channel, `TGMODE`), below the point where a channel overflows.

## Dust without infrared (written 2026-12-07)

Measured on the pass of 2026-12-07 13:25 (colour negative, twice the
exposure), offline. **[hw]**

- Dust is not black. Places of 100 to 200 pixels still pass 20 to 35 % of the
  light, the darkest 7 to 11 %, and about the same share in all three
  channels (0.29, 0.24, 0.26 for one). So a pass exposed until the film is
  white would not leave the dust standing: at four times the exposure a speck
  that passes a quarter looks like film.
- Red below 0.75 of the densest film of the frame (0.05th percentile of red)
  is dust: 3 to 35 places a frame, and of the 53 largest shown on a sheet
  all but two or three are specks and fibres, by eye. Red has the least
  range on a negative (base 47000, densest 7500), so the picture does not get
  there. A speck on thin film would have to be nearly black: this finds the
  dust on the dense parts of a frame.
- Darker than the film around it in every channel is not enough: a quarter of
  the light gone, in all channels, holds for about 1000 small places a frame,
  most of them picture (twigs, leaves, gaps, lights). Neither how neutral the
  place is (largest over smallest dip of the three channels: 1.21 for dust,
  1.24 for the rest), nor how sharp its edge, nor how alike the channels are
  inside it (correlation red to green 0.956 against 0.960), nor its width per
  channel tells the two apart.
- What does, in part: dust stands alone on smooth film. Small (at most 5
  pixels from its middle to its edge), the film around it no more uneven than
  1.6 times the grain of the frame and nothing else dark within 20 pixels:
  5 to 60 places a frame, about two of three dust by eye; 389 in a frame full
  of small bright things.

`python3 tools/passes/dust.py <pass.raw>` writes both kinds as a mask per frame
(255 sure, 128 likely, the size of frame-N.tif) and a sheet of the places to
check by eye. It repairs nothing. Scratches scatter light and stay bright:
not found.
