# Glossary

The words the code and the documents use, in alphabetical order, each with the file or the page where it matters.
Paths are from the root of the repository; a page of `docs/protocol/` is linked. A word in *italics* has an entry of
its own.

If you know nothing yet, read these first: *holder*, *strip*, *frame*, *line*, *pass*, *exposure*, *sensor speed*,
*register*, *sequence*, *step*, *Station*, *densities*, *chain*.

## A

**AFE.** The analog front end: the chip between the sensor and the converter. It has a *gain and offset* for each
colour. The arithmetic is in `optiscan/plustek/chip/afe.py`.

**After pass.** The state a pass leaves with the holder inside at the *home sensor*. The next pass can begin from it
without a new *load*: `scan --after-pass`, the stage `after_pass`.

**Ahead.** The *join* of a frame done while the scanner reads the next one, in a process of its own
(`app/scanning/ahead.py`). Off unless "Join frames during the scan" is ticked in the settings.

**App-cache.** The folder `OptiScan data/app-cache` in a scan's folder: what the editor measured and scaled down. It can be deleted
and is made again (`app/scans/openscan.py`).

**Auto.** How the editor develops a colour negative unless told otherwise: *film base*, *balance* and brightness
measured by `measure_auto` in `optiscan/picture/develop.py`.

## B

**Backward pass.** A pass with the motor turning the other way, so its lines come from the end of the frame. See
*there and back*.

**Bad pixel.** A pixel of the sensor that is wrong in every line and so draws a column through the picture. Found from
the *dark and white lines* by `optiscan/picture/defects.py`.

**Balance.** How the density of red and blue is laid on that of green, so that grey is grey. See *densities*.

**Bulk.** The USB transfers that carry much data: tables to the scanner on endpoint `0x02`, image lines from it on
`0x81`. In a recording they are the lines `BULK`, and their bytes lie in a `.bulk` file beside the log, which is not in
the repository.

**By hand.** See *holder pushed by hand*. In Cut table, "by hand" means a cut set by a person and not found by the
program.

## C

**Calibration.** What is done before a pass so that open light reads the same across the film: *gain and offset*
first, then the *shading table*. `optiscan/plustek/sequences/calibrate.py`, [calibration.md](protocol/calibration.md).

**Capture.** A USB log of Plustek's program with the author's 135, in `captures/`. The logs from owners are in
`recordings/` (see *recording*).

**Carriage.** The part that moves inside an 8200i and an 8300i, while the *holder* stands still.
[opticfilm-8200i.md](protocol/opticfilm-8200i.md).

**Chain.** The steps from *densities* to the finished picture, written in `optiscan/picture/chain.py` and once more in
the shader `app/static/edit/gl.js`. In the notes a "chain of frames" is another thing: frames scanned in one run
without going home in between.

**Channel.** One colour of three: red, green or blue, in this order in every file. The *infrared pass* is kept apart.

**Cold start.** The first *sequence* after the scanner was switched on: start-up *registers*, then, when a holder is
in the slot, a short move. It is refused by a scanner that was started already. `optiscan/plustek/sequences/start.py`.

**Crossing.** A quick pass over a stretch where nothing is to be scanned, made to get the holder to the next frame
without going home. `crossing_pass` in `optiscan/plustek/sequences/framescan.py`.

**Cut, `cut.json`.** The *windows* of the frames of a scan: for each its first and last line and its first and last
pixel. Changed in the window Cut table (`app/static/cut/cut.js`), used by everything after it.

## D

**Dark and white lines.** Lines read before a pass with the lamp off, and in open light. The *shading table* is
reckoned from them. They are kept as `dark-lines.bin` and `white-lines.bin` in the scan's folder.

**Densities.** How dark the film is at each point, per colour, balanced and put on a scale from 0 (the *film base*) to
1 (the densest place). The server sends them to the page, which makes the picture on screen out of them. `density` in
`optiscan/picture/develop.py`, class `Densities` in `app/scans/openscan.py`.

**Develop.** To make a positive picture of the samples of a frame. `optiscan/picture/develop.py`.

**dpi.** Lines per inch along the film. Across the film a line of a 135 always has 5184 *pixels*, or 10368 at *sensor
speed* 1, so a pass at 300 dpi has few lines but no fewer pixels. In the vendor's scans on the other models the pixels
across become fewer too.

**Driver.** Two things: the whole package `optiscan/`, and the class `Driver` in `optiscan/plustek/driver.py`, which
checks the state of the scanner and runs its *sequences* for a program.

**Dust marks.** What a person painted over dust and scratches in the window Dust, kept in `OptiScan data/dust-marks/marks.json` of
the scan. The repair is made from them. `app/scans/dust.py`.

## E

**Eighth step.** See *half, quarter, eighth step*.

**Eject.** The move that brings the holder out and leaves the scanner ready for the next one. *Quit* makes the same
move and then puts the scanner to sleep. `optiscan/plustek/sequences/quit.py`.

**Exposure.** How long the sensor gathers light for one *line*, as a multiple of the vendor's *line period*. Exposure
2 is twice the light and twice the time. Numbers in between, as 2.5, are allowed: the period is a multiple of 16 ticks
(`PERIOD_STEP`). A whole pass takes 1 to 8 (`EXPOSURES`), a pass of one frame on a 135 up to 12 (`ChannelPasses` in
`framescan.py`). `scan_table` refuses a period at which the motor cannot keep up.
`optiscan/plustek/sequences/scan.py`, [exposure.md](protocol/exposure.md). In Edit there is also a brightness that
some code calls exposure; that one changes only the picture.

## F

**Far end.** Where the holder stands after a preview of the strip went all the way in: the end away from the *home
sensor*. The next scan starts from there, backward. `far_end` in `optiscan/plustek/sequences/framescan.py`,
`strip_far` in `Driver`.

**Fast move.** A move of the holder without reading lines. Its *steps* are chosen apart from those of a pass
(`optiscan/plustek/chip/moves.py`).

**Fill.** How much of the converter's range a pass used, and whether it clipped. Scan quality in the editor shows it.
`optiscan/picture/fill.py`.

**Film base.** The clear film without a picture. On a colour negative it is orange, and it is the brightest place of
the film. All *densities* are measured from it.

**Frame.** One picture on the film. The strip holder has six places for them. For 8200i and 8300i it is also what lies
over the light at one time.

**Front end.** See *AFE*.

## G

**Gain and offset.** The two settings of the *AFE* for each colour: how much the signal is amplified (code 0 to 63)
and where black lies. They are chosen in the *calibration*. More gain does not lower the noise; more light does.

**GL126.** The chip that runs these scanners. Its *registers* are what the driver writes.
[chip.md](protocol/chip.md).

**GPIO.** Pins of the USB controller, read with a request of their own (`read_gpio` in
`optiscan/plustek/chip/usbio.py`). One byte tells a scanner that was just switched on (`00`) from one that was started
(`01`).

## H

**Half, quarter, eighth step.** How finely the motor is driven. The vendor's program drives a 135 in half steps. This
driver makes its passes at 3600 and 7200 dpi in eighth steps, which are quieter, and those below 3600 in half steps.
*Fast moves* are in eighth steps from the command line; the editor makes them in half steps unless Settings say
otherwise. Quarter steps are used on the 135 only in the trial `steptest`. [holder.md](protocol/holder.md).

**Handover.** The way another program, NegPy, gets the frames of the editor as *linear* negatives.
`app/scans/handover.py`.

**Holder.** The plastic frame with the film. A 135 and a 135i pull it through with a motor. There is one for a *strip*,
one for mounted slides and one for panoramas; the picture tells which it is (`optiscan/film/framefind.py`).

**Holder pushed by hand.** An 8200i or 8300i: a person pushes the holder from frame to frame, and the scanner scans
what lies over the light. `BY_HAND` in `optiscan/plustek/models.py`, class `ByHand` in
`optiscan/plustek/model8200i/editor8200i.py`.

**Home sensor.** The switch that tells that the holder is at its starting place inside. It and the sensor at the slot
are read in the same bit of the status register; a bit of register `0x32` chooses which (`HOME_SENSOR` in
`optiscan/plustek/chip/sequence.py`).

## I

**Infrared pass, `infrared.raw`.** Lines read by infrared light. Colour film lets it through and dust does not, so it
shows the dust alone. The 135 has no such light. `optiscan/picture/infrared.py`, [infrared.md](protocol/infrared.md).

**Interrupt endpoint.** The USB endpoint `0x83`, on which the scanner sends a byte by itself. On a 135 and a 135i `08`
says that the holder was pushed in, the others are buttons (`BUTTONS` in `optiscan/plustek/driver.py`). An 8200i and an
8300i send only buttons, and `08` is one of them (`BUTTONS` in `optiscan/plustek/model8200i/of8200i.py`).

## J

**Join.** To put several passes of a frame with different *exposures* into one, taking for each colour the light of
every pass where it did not clip. `optiscan/picture/merge.py`, called by `app/scanning/joins.py`.

**Journal of actions.** A list of what a person did in the editor and what it answered, kept on the computer. Off
unless switched on. `app/system/actions.py`, `tools/practice/journal.py`.

## L

**Learned.** An optional start for a frame's corrections, reckoned from the frames a person exported before.
`app/scans/learn.py`.

**Level.** Mostly a size of a picture: 0 is full size, each further one half of it (`Densities`). In the *calibration*
it is a brightness that open light is brought to, as in `--vendor-levels`.

**Line.** One reading of the sensor across the film: on a 135, 5184 *pixels* of three 16-bit numbers, 31104 bytes. The
lines follow each other along the film. At 3600 dpi a whole *pass* has 36219 of them.
[calibration.md](protocol/calibration.md#image-data).

**Line period, LPERIOD.** The time of one line in ticks of the chip's clock, in the registers `0x7d` to `0x7f`. The
vendor's 14000 ticks are *exposure* 1, 5.6 ms on a 135.

**Linear.** Samples in proportion to the light, with no tone curve: a *pass.raw*, the TIFF negatives, a DNG (whose finished picture is linear light too).

**Load.** Pulling the holder in after it was pushed to the stop, until it stands at the *home sensor*.
`optiscan/plustek/sequences/load.py`.

## M

**Mirror.** To turn the picture over across the film, for a film that lies in the holder with the other side up.

**Model.** One of the scanners the driver knows: 135, 135i, 8200i, 8300i. `optiscan/plustek/models.py`. In the tests a
`Model` is a made-up scanner that answers as a real one would.

**Motor table.** See *ramp table*.

## N

**Normal scan.** In the notes: a frame scanned with one pass, both rows of the sensor averaged to 5184 pixels a line.
It is said in contrast to *OptiScan* with several exposures and to *Ultra 7200*. The page has no switch of this name.

## O

**Offset.** See *gain and offset*.

**Oneway.** The command that scans a strip without idle moves: preview on the way in, frames on the way back.
[strip.md](protocol/strip.md).

**Open light.** Light with no film in the way, the brightest the sensor sees.

**OptiSave.** An option of the TIFF export: a frame that is less sharp than its pixels could show is written smaller.
`optisave` in `app/scans/exports.py`.

**OptiScan.** Two things. The program. And the tick beside a frame: after its first pass the frame is passed again at
longer *exposures* that green and blue can take, and the passes are *joined*. That lowers the noise. The code calls
the list of exposures the *sweep*.

## P

**Pass.** One run of the film past the sensor with the lines read, over the whole holder or over one frame. A scan of
frames is made of several.

**`pass.raw`.** The lines of a scan as they are, one after the other, without a header. The size tells the number of
lines; `pass.json` beside it says so when a line is not 5184 pixels. Everything after the scan starts from this file.

**Pixel.** A place across the film: a line has 5184 of them, or 10368. The film lies in the middle ones; `ACROSS` in
`optiscan/film/frames.py` says which.

**Plan.** Which lines to pass and at which *exposure*. The page asks for the plan of a preview (`Station.plan`);
`scan --plan` takes one from `prescan`; `from_where` in `optiscan/plustek/sequences/framescan.py` plans the passes
from the place where the holder stands.

**Positive.** The picture as one wants to see it. Also film that is one already: a slide.

**Prescan.** The command `optiscan prescan`: a quick pass at 300 dpi that measures what exposure each frame can take.
The same kind of pass in the editor is the *preview*.

**Preview.** The quick pass behind the button Preview. It finds the frames and says what exposure they can take. 300
dpi on a 135 and 135i; an 8200i makes it of one frame at 600 dpi, an 8300i out of a pass at 1200.

**Profile.** What is different for a *model* in the sequences: `Profile` in `optiscan/plustek/models.py`. The 8200i
and 8300i have another class of that name in `optiscan/plustek/model8200i/of8200i.py`. In the export a profile is a
colour profile (ICC).

**Proven step.** A named *sequence* that has run on a scanner of that *model*, listed in `PROVEN` of
`optiscan/plustek/models.py`. Others are sent only by a *trial build*. The 135 has no such list: `writable` says its
sequences may be sent.

## Q

**Quarter step.** See *half, quarter, eighth step*.

**QuickScan Plus.** Plustek's program for the 135 and 135i. It and this driver cannot use the scanner at the same time.

**Quit.** What the vendor's program does when it ends: the holder comes out, the scanner goes to sleep (*standby*).
The next *cold start* needs the scanner switched off and on. `optiscan/plustek/sequences/quit.py`.

## R

**Ramp table.** The times between the motor's steps, from slow to fast: the motor starts and ends a move along it. Also
called motor table; the curve is the three numbers it is reckoned from. 256 entries, 1024 for *fast moves* in *eighth
steps*. `optiscan/plustek/chip/motor_tables.py`.

**Recording.** A log of the USB traffic of a program with a scanner. Those of owners are in `recordings/`, the
author's own in `captures/`. The tests replay them.

**Refused.** The error a *driver* raises when it does not begin a step: the scanner is not in a state the step may start
from, the holder was not pushed in in time, or the model is not written to. Nothing was sent then. `Refused` in
`optiscan/plustek/driver.py`.

**Register.** One byte of the chip with an address from `0x000` to `0x1ff`. Nearly all the driver does is writing and
reading them: exposure, motor, lamp, start. Names and bits: [chip.md](protocol/chip.md).

**Ring.** One of the three ways to lay the *sectors* round the picture in Edit; the others are Large and Tiles.
`geometry` in `app/static/edit/ring.js`.

**Run log.** What the driver of a 135i, 8200i or 8300i writes of every transfer of a step, in the format of *usbtrace*.
`optiscan/core/runlog.py`.

## S

**Scanner Tester.** A small application for owners of scanners the author does not have. It records the program they
scan with, or runs the steps of this driver one by one, and packs the result. `tools/tester/`.

**Scans folder.** Where the editor keeps the scans, a folder for each. The table of its files is in
[architecture.md](architecture.md).

**Sector.** A cell beside the picture in Edit that shows it with a small correction and applies it with a click. Six
for colour, four for tones: `SECTORS` in `optiscan/picture/chain.py`.

**Sensor speed.** Which rows of the sensor are read. 2 is the vendor's: one row, 5184 pixels. 1 reads both rows, 10368
pixels, half a pixel apart; the *shading table* is then applied by `optiscan/picture/wide.py` and not in the chip. A
scan at 3600 dpi uses 1 and averages the two. [sensor-rows.md](protocol/sensor-rows.md).

**`sensor.raw`.** The lines of a pass at *sensor speed* 1 as the scanner sent them. `pass.raw` is made of it.

**Sequence.** A series of transfers that does one thing, as load or scan. Each is a class on top of `Sequence` in
`optiscan/plustek/chip/sequence.py`, and most are copied from *recordings* of the vendor's program.

**Session.** All from switching on to the holder coming out: start, load, scan, quit. Also the command that does it.
The module `optiscan/plustek/chip/session.py` has the values that are sent in it.

**Shading table.** For every pixel and colour, what to subtract and what to multiply by, so that open light is even
across the film. The chip applies it to each line. `optiscan/plustek/chip/shading.py`.

**Shape.** The size of a line, the tables and the clock of a scan at one resolution of one model. `Shape` in
`optiscan/plustek/chip/session.py`.

**Simulated driver.** A class that behaves as a *driver* and plays a stored pass. The editor runs with it when started
with `--simulate`. `app/scanning/simulated.py`.

**Snapshot.** What the *Station* tells the page about the scanner: the stage, the work under way, messages. The page
asks for it over and over (`GET /api/scanner`).

**Stage.** Where in a *session* the scanner stands, told by reading its registers: `cold`, `cold_no_holder`,
`started`, `loaded`, `after_pass`, `ejected` or `other` on a 135 (`Driver.stage`). The other models have names of
their own.

**Standby.** The sleep a scanner is put into by *quit*: a bit of register `0x31`.

**Station.** The part of the editor that owns the *driver*. It has one thread that does one job after the other;
nothing else talks to the scanner. `app/scanning/scanner.py`.

**Step.** Four things: a step of the motor (*half, quarter, eighth step*); a named sequence that needs leave to be
sent (*proven step*); the size of a correction in Edit (`STEPS` in `optiscan/picture/chain.py`); and one item of a
sequence's method `steps`.

**Streak.** A line along the film from a pixel that reads a little lighter or darker than its neighbours. Taken out by
`optiscan/picture/stripes.py`.

**Strip.** A cut piece of film with up to six frames, and the holder for it. In the code also the picture of a whole
pass, and work on several frames without going home in between (`strip_preview`, `strip_frames` of `Driver`).

**Sweep.** The list of *exposures* one frame is passed with. Also a trial command that reads single lines at many
settings without moving the holder.

## T

**There and back.** The passes of one frame made forward and backward in turn, so that no time goes into moving back.
A backward pass lies a little beside the forward one and is moved into place before the *join*.
[there-and-back.md](protocol/there-and-back.md).

**Toggle.** The vendor's scan with infrared on a 135i: colour and infrared lines in turn in one pass.
`optiscan/plustek/model135i/toggle.py`.

**Trial.** A command that sends the scanner something new to measure one thing. `optiscan/plustek/trials/`.

**Trial build.** An application for owners of a scanner whose steps are not all *proven*: it may send those named when
it was built. In a checkout the variable `OPTISCAN_TRIAL` names them. [packaging/README.md](../packaging/README.md).

## U

**Ultra 7200.** The resolution that keeps both rows of the sensor apart: 10368 pixels across and 7200 lines per inch.
The lens shows no more detail than at 3600, but the noise is lower.

**Unit pins.** Bits that read differently from one 135i to the next, so that they say nothing about its state.
`UNIT_PINS` in `optiscan/plustek/chip/sequence.py`.

**usbtrace.** The recorder for Plustek's program on a Mac, and the format of its logs.
[tools/usbtrace](../tools/usbtrace/README.md).

## V

**Vendor.** Plustek, and its programs and drivers. "The vendor's exposure" is the one its program uses.
`--vendor-levels` and `--vendor-speed-moves` do as it does where this driver has a way of its own.

## W

**Weave.** A plan for neighbouring frames that need several *exposures*: the first exposure of all of them in one go,
then the second of all, and so on, without going home in between. At 300 dpi every other one runs backward, at 7200
all run forward. `ultra_weave` and `preview_weave` in `optiscan/plustek/sequences/framescan.py`.

**Well.** How much light a pixel holds before it is full. With it the longest *exposure* of a colour is reckoned.
`optiscan/film/meter.py`.

**White lines.** See *dark and white lines*.

**Window.** Three things: an opening of the holder (`WINDOWS` in `optiscan/film/frames.py`); the part of a pass that
is a frame, as in *cut.json*; and a tab of the editor: Scan, Cut table, Edit, Dust, Export.
