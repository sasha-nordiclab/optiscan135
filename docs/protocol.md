# NordicLab OptiScan 135: OpticFilm 135 protocol notes

Device: Plustek OpticFilm 135, USB `07b3:1422`, product string "Film Scanner",
bcdDevice `0x0702`, vendor-specific class, one interface with three endpoints.
3600 dpi, motorized film holder, no infrared channel.

Each statement below says where it comes from:

- **[mac]** disassembly of the vendor macOS driver, `ScanApi.framework` 1.0.0.18
  (x86_64, built 2020, C++ symbols present)
- **[cfg]** the vendor config `ScanInfoVID_07B3_PID_1422.plist` in that framework
- **[135i]** protocol notes of `cgillinger/opticfilm135i-linux`, taken from USB
  captures of the Windows driver on the OpticFilm 135i (`07b3:1436`)
- **[hw]** read from the author's own scanner

## Chip

The vendor driver handles `07b3:1422` and `07b3:1436` with the same code and
always instantiates its `CGL126` class (`CGL125` is the base class). **[mac]**
The marking on the chip itself has not been checked.

## Transport

Everything except image data goes over control transfers on endpoint 0. **[mac]**
The ASIC decodes `wValue` and ignores `bRequest`, at least for reads: the macOS
driver sends `bRequest = 0xA0` for every request **[mac]**, the Windows driver
sends `0x04` and `0x0C` **[135i]**, and on this scanner register reads with
`0x04` and with `0xA0` return the same values with a valid `0x55` acknowledge
**[hw]**. Writes have not been tried.

| Operation | Dir | wValue | wIndex | Data | Source |
|---|---|---|---|---|---|
| Register read | IN | `(reg & 0x100) \| 0x8E` | `(reg_lo << 8) \| 0x22` | 2 bytes: value, `0x55` | [mac] [135i] |
| Register write (single) | OUT | `(reg & 0x100) \| 0x83` | 0 | reg_lo, value | [mac] [135i] |
| Register write (batch) | OUT | `0x83` / `0x183` | 0 | (reg, value) pairs, at most 64 bytes | [mac] [135i] |
| Bulk transfer setup | OUT | `0x82` | — | 8-byte descriptor | [mac] [135i] |
| End of read transaction | OUT | `0x8D` | — | 1 byte | [mac] |
| GPIO read | IN | `0x8A` | `0x26FE` | 1 byte | [135i] [hw] |
| Hardware reset | OUT | `0x8B` | 4 | 1 byte | [mac] |

The register read has a second form in the driver (`wValue 0x8A`,
`wIndex (reg << 8) | 0x0A`) that the normal path does not select. **[mac]**

The GPIO read returns `0x00` on this scanner after power-on and `0x01` after
init, so it reflects state, not the model. **[hw]** The 135i project calls this
value "chip id" and reports `0x01`; SANE's genesys backend names request `0x8A`
`GPIO_READ`.

Image and table data use bulk endpoints (`0x81` IN, `0x02` OUT), buttons and
sensor events the interrupt endpoint `0x83`. **[135i]** Not verified here.

## Status registers

Named by the vendor config; none verified by us yet. **[cfg]**

| Config key | Value | Reading |
|---|---|---|
| `LoaderSensorReg` | `0x101,0x08` | holder present: reg 0x101 bit 0x08 |
| `LoaderHomeSensorReg` | `0x32,0x02,0` | holder home sensor: reg 0x32 bit 0x02, active low |
| `LoaderInterruptReg` | `0x32,0x01,1` | reg 0x32 bit 0x01 |
| `StandbyReg` | `0x31,0x80` | reg 0x31 bit 0x80 |
| `RegStop` | `0x3a,0` | — |
| `AfeReadReg` / `AfeWriteReg` | `0x50,0x107,0x108` / `0x51,0x5d,0x5e` | indirect AFE access |

First reading on hardware, 2026-12-06, just after power-on, vendor application
closed, holder state not noted: **[hw]**

| Register | Value |
|---|---|
| 0x001 | 0x00 |
| 0x031 | 0xff |
| 0x032 | 0x82 |
| 0x035 | 0x00 |
| 0x101 | 0x40 |
| GPIO | 0x00 |

Reg 0x01 = 0x00 matches the start-up value reported for another OpticFilm 135;
the 135i project names it "cold, never homed". **[135i]**

## Vendor config

`tools/vendor_config.py` decodes the plist: 116 base register pairs, 8 AFE
pairs, per-speed and per-mode overrides, motor curve, gains. Against the 135i
file only one shared setting differs (`StaggeredLine`, -4 vs 4); the 135i adds
its infrared keys. **[cfg]**

## Vendor debug log

The driver reads `Debug` from the plist section `Add-On` (normally `0`) at start
and uses it as a level. **[mac]** Tried with `Debug = 4` on one 3600 dpi, 48-bit
scan (2026-12-06): **[hw]**

- Level >= 1: the whole register file (0x001-0x120, 288 registers) is written to
  `~/Documents/RegInfo_MASTER_<stage>.txt` at `Zerooffset`, `MaximizeGain` and
  `StartScan2_Page0` (and at `SetScanParam`, not seen in this run). Copies are in
  `captures/2026-12-06-vendor-scan/`; compare them with `tools/regdump.py`.
- Level >= 1 also makes the driver store its calibration results in the plist
  (`Output - Pos_Gain_Front_3600`, `Output - Pos_Offset_Front_3600`,
  `Output - AnalogAutoGain_3600`, ...).
- Level >= 2: a `GeneScan_Output_Front_<w>_<h>_48Bit_Page 0.raw` file is created
  in `~/Documents`; it stayed empty. Its name gives the scan window: 5184 x 36000.
- Level 4 is meant to write a call trace to
  `~/Library/Application Support/Plustek/Debug_Info.txt`, but the path variable
  the logger checks is never set, so only a two-line header appears. **[mac] [hw]**

So the log gives register snapshots, not the order of writes or the motor
commands between them. It does not replace a USB capture.

What the snapshots show: at scan start the registers equal the vendor base
table plus the `Speed2` overrides wherever the config defines them (0x06, 0x16,
0x18, 0x52-0x57, 0x5a-0x5b, 0x70-0x73, 0x7e-0x7f, masked 0x3a, 0x3c, 0x4f).
46 of 288 registers differ from the base table; the rest of those are values
the driver computes (exposure and line timing around 0x20-0x2e, 0x26-0x27,
0x86-0x87, 0xa5-0xab). 21 registers change between the three stages.

## USB trace of a vendor scan

`tools/usbtrace` records every USB transfer of QuickScan Plus on macOS. One
session was recorded on 2026-12-06: start the app, insert the holder, scan at
3600 dpi 48-bit, quit. 635 s, 9462 transfers, none failed. **[hw]**

- `captures/2026-12-06-usbtrace-3600/usb.log`: all control transfers and the
  lengths of all bulk transfers
- `captures/2026-12-06-usbtrace-3600/bulk-out/`: the 17 tables the driver sent
- `tools/tracelog.py`: prints the log as register writes, reads, polls and moves

The image data itself (1.13 GB) is not in the repository.

What the trace shows, by time:

| Time, s | What happens |
|---|---|
| 0.7 | GPIO read, base register table written (the 116 pairs of the config), AFE registers written through 0x51/0x5d/0x5e |
| 1.05 | First move: two 512-byte tables sent, feed registers 0x3d-0x3f = 6690 steps, start with `0x0f = 01`, reg 0x101 polled until it settles |
| 3-25 | Idle: reg 0x101 and 0x31 read every 5 s |
| 25.2 | One byte on the interrupt endpoint, then two moves: 6690 and 71490 steps |
| 37.9-39 | Scan register set written (base table with `Speed2` values), then six short captures with feed = 1 (calibration) |
| 39.6-40.7 | Two 62976-byte tables and seven 512-byte tables sent, scan started |
| 40.7-245 | Image data only, 1.12 GB at about 5.5 MB/s; no control transfer during the scan |
| 250 | Stop |
| 634.5 | On quit: one move of 3090 steps |

The transfers match the wire format above, with `bRequest = 0xA0` throughout.

## Register names

The register map matches the GL124 map in SANE's genesys backend
(`gl124_registers.h`, `low.cpp`), which also reads status at 0x101 for GL124 and
GL128. Names below are SANE's; that they mean the same on this chip is inferred
from the trace, bit by bit where noted. **[hw]**

| Register | Bits |
|---|---|
| 0x01 | SCAN 0x01 |
| 0x02 | ACDCDIS 0x40, AGOHOME 0x20, MTRPWR 0x10, FASTFED 0x08, MTRREV 0x04 |
| 0x03 | XPASEL 0x20, LAMPPWR 0x10 |
| 0x09 | BACKSCAN 0x08 |
| 0x0f | write 01 to start a move or scan |
| 0x3d-0x3f | FEEDL, number of steps, big-endian |
| 0x100 | MOTMFLG 0x02, DATAENB 0x01 |
| 0x101 | PWRBIT 0x80, BUFEMPTY 0x40, FEEDFSH 0x20, SCANFSH 0x10, HOMESNR 0x08, LAMPSTS 0x04, FEBUSY 0x02, MOTORENB 0x01 |

Seen in the trace: MOTORENB is set exactly while a move runs; FEEDFSH appears
about 0.14 s before a counted move ends and stays; LAMPSTS is set after
`0x03 = 30`; PWRBIT is clear after power-on (0x101 = 40 or 48) and set after
init (d8). HOMESNR is the bit the vendor config calls the loader sensor
(`LoaderSensorReg = 0x101,0x08`).

The loader sensor follows the holder at the slot. Read-only watch on
2026-12-07, scanner just powered on, motor off, the owner pushing the holder in
and pulling it out by hand several times: 0x101 switched between 40 and 48 six
times each way, and with it reg 0x100 bit 7 (70 / f0) and reg 0x32 bit 2
(82 / 86); gpio, 0x31 and 0x02 did not change. The watch began with the holder
out and 0x101 = 40, so the bit set means a holder is at the slot. **[hw]**
All earlier d8 / 48 readings (the vendor trace at start, our first init) were
therefore taken with a holder inserted.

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

Reading of this, not yet tested by sending anything:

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
driver computes them is in "Motor tables" below.

### Motor tables

`CAsic::GetMotorTable` (with `GammaCurve`, `ConvertPPS`, `MotorUnitTime`,
`PixelClock`; the scan clamp in `SetSTEPNO`) builds every table from
`Motor/Curve = 30,3000,180`. `optiscan/motor_tables.py` has it as `curve_table`;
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
- The scanner does quarter steps. Trial of `optiscan/steptest.py` on 2026-12-07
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
  feed distance, and the pass has FEEDL = 1. `scan` (`optiscan/scan.py`; the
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

## Vendor start with no holder (2026-12-07)

`captures/2026-12-07-no-holder-start/usb.log`: scanner just powered on, no
holder, application started, left idle about ten seconds, quit. Quiet. **[hw]**

- The two start-up passes are the same transfers as with a holder. After them
  0x101 reads d0 (d8 with a holder) and 0x31 reads ff (f7 with a holder).
- The standby and sensor block (see "Cold start, step by step") follows as
  usual: `31 = 7f`, back to ff; `32 = 99`, and
  with that 0x101 reads d8 and 0x32 reads 9d; `36 = fc`, `33 = 8e`; `32 = 9f`,
  0x101 reads d0 again, 0x32 reads 9b and is written back as 9b.
- **There is no start-up move.** No `09 = 08`, no table upload, no `0f = 01`:
  the driver goes straight to the closing writes (`0x8c` twice, 0x0b/0x13/0x0b,
  `03 = 00`, `31 = ff`). The start-up move is made only when the loader sensor
  shows a holder.
- Reg 0x02 stays at 78 from the base table; `02 = 58` is not written.
- On quit: `03 = 00`, the sensor block once more, 0x31 left at 7f (standby), then three
  standard requests on endpoints 0x81, 0x02, 0x83 (clear halt). The chip stays
  initialised (gpio 01) after the application is gone.

## Image data

Worked out offline from the scan in `captures/2026-12-06-usbtrace-3600` (start at
t = 40.668 s) and the bulk data stored with it. **[trace]**

Geometry registers written before the start, names as in SANE's GL124:

| Register | Value | Meaning |
|---|---|---|
| 0x82-0x84 STRPIXEL | 35 | first pixel |
| 0x85-0x87 ENDPIXEL | 5219 | so 5184 pixels per line |
| 0x25-0x27 LINCNT | 36219 | lines |
| 0x2c-0x2d DPISET | 1200 | with 0x05 = 40 |
| 0x7d-0x7f LPERIOD | 14000 | |
| 0x04 | 42 | 16 bit |
| 0x01 | 23 | scan, shading applied in the chip (DVDSET); the calibration scans use 03 |
| 0x02 | 30 | motor power and AGOHOME |
| 0x03 | 30 | lamp on |

The data is read in requests of 497664 bytes (`0x82` descriptor, address
0x10000000, then bulk IN on endpoint 0x81) about every 90 ms; 2263 full requests
and one of 342144 bytes: 1 126 555 776 bytes = 36219 lines x 31104 bytes, to the
byte.

Line format:

- 5184 pixels, each three samples, each a little-endian unsigned 16-bit number
  (31104 bytes per line). The first 31 pixels are covered (dark).
- The three samples of a pixel come from three sensor rows that see the film
  12 lines apart: sample 0 sees a given place 24 lines after sample 2, sample 1
  12 lines after. The vendor config has `LineSpace = -24` at `UnitDPI = 7200`.
  Shifting the samples by 24, 12 and 0 lines removes the colour fringes
  (`tools/scandata.py`, picture in `scan-head-preview.png`).
- Sample 0 is red, sample 1 green, sample 2 blue (`PixelBGR = 0` in the config).
  Checked on a full pass of a colour negative: the orange film base comes out
  orange, and the vendor's pictures match channel for channel.

One pass covers the whole holder. 36219 lines at 3600 per inch are 255 mm; the
vendor application cut six pictures of 4926 x 3456 pixels (16 bit, 3600 dpi) out
of that pass. Across, 5184 pixels are 36.6 mm, of which 3456 are kept.

The first recording kept only the first 64 MB of image data (1888 lines, the
leading edge of the holder). The second, `captures/2026-12-07-full-strip-3600`
(`OPTISCAN_TRACE_KEEP_MB=2048`, colour negative scanned in the application's
positive mode), has the whole pass; its 1.1 GB of bulk data is not in the
repository. Same geometry: 5184 pixels, 36219 lines. **[trace]**

Compared with the six TIFF files the application saved from that pass:

- A saved picture is the raw pass transposed: picture x = line number, picture
  y = pixel number, no mirroring. Picture 1 (4945 x 3468) starts at raw line
  3625, pixel 936 (lines counted after the colour shift).
- The six pictures start near lines 3624, 8992, 14352, 19720, 25080, 30456: a
  step of about 5366 lines, the 38 mm frame pitch of 35 mm film. All start at
  pixel 936-952 and are 3468 pixels high; widths vary by a few pixels (4932 to
  4945), so the application finds the frames in the image.
- Fine detail matches (correlation 0.96-0.995 per picture at 1/8 size, 0.99 at
  full size for picture 1). The values are not the raw ones: the application
  applies a separate tone curve to each channel, close to a power law (for
  picture 1 about raw^0.71 for red, raw^1.05 for green, raw^1.5 for blue), and
  a 3x3 matrix fits worse than those curves. With the curve taken out, 1-3 % of
  the signal is left unexplained, about the size of the pixel noise. How the
  curves are chosen is not worked out; that is the application's own processing
  and not part of the scanner protocol.

The holder itself shows in the data (green, middle of the line, same pass): its
bars read about 620, film 3400 and more, open light before the first bar 65535.
The six windows are lines 3545-8661, 8917-14025, 14293-19398, 19672-24764,
25046-30130, 30408-35494 (after the colour shift) and pixels 942-4432: about
5100 x 3490, with bars of about 260 lines between them. The vendor's pictures
start 35-80 lines inside these windows. The leading edges of the holder (lines
about 550, 950, 1810) lie within 9 lines of each other in the two recordings,
so a loaded holder comes to rest at the same place. `optiscan/frames.py` cuts the
windows, looking for each edge within 120 lines (60 pixels) of these places,
and writes them as 16-bit TIFF with the raw values (`optiscan/tiff.py`); no tone
curve, no inversion of negatives.

## Calibration

Before every scan the driver calibrates with the holder loaded; the sensor then
looks past the leading edge of the holder at open light. Steps as seen in both
scan traces (times of `captures/2026-12-07-full-strip-3600`), all with
`0x0f = 01` and reg 0x01 = 03 unless noted. **[trace]**

| t, s | Pixels x lines | Lamp (0x03) | Front end | What it gives |
|---|---|---|---|---|
| 34.89 | 512 x 1 | 30 on | gain codes 0, offsets +128 | level at one offset |
| 34.96 | 512 x 1 | on | offsets +255 | level at another: slope of the offset DAC; coarse offsets set (here +3, -7, -4) |
| 35.05 | 5184 x 1 | on | gain codes 0 | white level; gain codes set (here 47, 37, 43) |
| 35.12 | 512 x 1 | on | offsets +128 | as the first pair, |
| 35.19 | 512 x 1 | on | offsets +255 | now with the gains: offsets set again |
| 35.57 | 5184 x 128 | 20 off, after 0.3 s | offsets 17, 22, 20 | dark lines |
| 36.39 | 5184 x 128, 0x01 = 23 | 30 on | offsets 26, 34, 30 | white lines, taken with the dark table loaded |

Front end: three gain registers (address 2, 3, 4, six bits) and three offset
registers (5, 6, 7, nine bits, bit 8 = minus), written through 0x51/0x5d/0x5e.
Gain code G gives 6 / (1 + 5 (63 - G) / 63): codes 47, 37, 43 are 2.64, 1.96,
2.32, the numbers the driver stores as `Output - AnalogAutoGain_3600`. That
formula is the one of Analog Devices' AD9826 family.

### From levels to codes

`optiscan/afe.py`, `tests/test_afe.py`. Read from the vendor driver decompiled
with Ghidra (`tools/ghidra/DecompileByName.java`; the C output is in
`local/ghidra/c/`, not in git) **[mac]**, and it reproduces every front-end
code of both scan traces exactly **[trace]**. Not yet run on the scanner by our
code.

How a calibration line becomes a level:

- Black, `CScan::ScanDark`: per channel the mean (integer) of the covered
  pixels at the start of the line, config `OpticalBlack` = "5,17": 17 pixels
  from the fifth. The lamp stays on; these pixels are dark anyway.
- White, `CScan::ScanWhite(…, 4)`: per channel the largest mean (integer) of
  four neighbouring pixels, blocks counted from pixel 0.

Steps, in the order of the table above (`CScan::Calibration` calls
`ZeroOffset`, `MaximizeGain`, `DarkShading`, `WhiteShading`):

1. `ZeroOffset`: gain codes 0. Black at offset 0x80 (`MinRefDAC`) = b0, at
   0xff (`MaxRefDAC`) = b1. `SetRefDAC` keeps diff = b1 - b0 (1 if zero).
   `AdjustOffset(-b1)`: offset = 255 + (-b1 x 127) / diff, C integer division,
   clamped to +-255; a negative offset is written as 0x100 + magnitude. Trace:
   b0 2544, 2642, 2583, b1 5112, 5117, 5068 give +3, -7, -4.
2. `MaximizeGain`, white line with these offsets and gain codes 0: gain =
   `LINEGAIN` / white (0x14000 = 81920 for all three), code =
   int(75.6 - 75.6 / gain) clamped to 0..63 (`CAfe::Gain(double&)`, type 1).
   Trace: white 30990, 41294, 34843 give 2.643, 1.984, 2.351 and codes 47, 37,
   43. The target is above full scale, as with the shading table.
3. `MaximizeGain` goes on: the black pair of step 1 again, now at the new
   gains; the same formula gives the offsets that bring black to zero (trace:
   +3, +3, +4) and a new diff per channel (6827, 5060, 5990).
4. `DarkShading`, before its dark lines: `AdjustOffset(LINEDARK)`, offset +=
   0x300 x 127 / diff: +14, +19, +16, so 17, 22, 20. The lamp goes off, motor
   power off, 0.3 s wait.
5. `DarkShading`, after them: `AdjustOffset(PIXELDARK)`, offset += 0x200 x 127
   / diff: +9, +12, +10, so 26, 34, 30. These stay for the white lines and the
   scan. (For a CIS sensor the driver adds the largest dark entry to
   `PIXELDARK`; for this scanner that term is zero.)

Other things read on the way:

- Front-end type: `CAfe::AfeIs` reads reg 0x0a; top bits 01 (start-up writes
  0x0a = 48) select type 1, or 3 if the config sets `HT8236`. Type 3 differs
  only in its top gain (5.85 instead of 6).
- The config has no `ADInputRange`, so `AdjustOffset` uses the measured diff.
  With it the step would be delta x range[1] / (gain x range[0] x 256).
- `CAfe::MeasureOffset(level)` (level x (InputRng + 1) x 5.0 / (192.0 x gain))
  is not what gives the steps of 4 and 5: its results are one count too high.
- `WhiteShading` calls `CAfe::AdjustGain(percent)` with `POSTGAIN` (100, 100,
  100): no change for most codes, but on a third owner's 135i it wrote the red gain once more a step lower after the
  white lines (30 to 2f, 33 to 32; 2026-12-20, `journal/2026-12-21/135i-jlwilliamsomaha.md`): it rounds down for
  some codes. Ours does not send it. It logs `PreLineAutoGain` / `PostLineAutoGain`.
- `SetDarkShading` writes dark + config `AddDark` and gain 0x4000 (0x2000 if
  the chip's GAIN4 bit is clear), then `SmoothDarkShading` if
  `PixelDarkFilter` asks for it.
- Each sample of the 128 dark or white lines is reduced by a trimmed mean
  (config `PixelDarkFilter` and `PixelGainFilter`, both "128,16,16"): the 16
  largest and the 16 smallest values are dropped, the other 96 averaged,
  rounding down.
- Not read: `CScan::NegativeCalibration`.

Shading table (`optiscan/shading.py`, `tests/test_shading.py`): uploaded to
0x10014000 after the dark lines and again after the white lines.

- One entry per sample of the line, in line order: dark, gain, both
  little-endian uint16; 15552 entries. The chip computes
  (raw - dark) x gain / 0x4000.
- On the wire, blocks of 512 bytes: 126 entries and 8 ignored bytes. The `0x82`
  descriptor announces 0xf6d8 bytes (123 blocks and 54 entries); the driver
  sends 124 whole blocks (62976 + 512 bytes).
- First upload: dark = the trimmed mean of the 128 dark lines (above), every
  gain 0x4000.
- Second upload: same dark; gain = min(floor(0x4000 x target / white), 0xffff),
  0xffff where white is 0; white = the trimmed mean of the 128 white lines
  (which the chip has already corrected with the first table), target =
  `PIXELGAIN` of the mode (0x14000 for red and green, 0x15000 for blue). The 31
  covered pixels at the start of the line come out as 0xffff. Computed from the
  lines of the two recordings, both tables of both come out equal to the
  driver's, entry for entry (`shading.level`, `dark_entries`, `final_entries`).
- The target is above full scale (1.25 and 1.31 times), so open light clips at
  65535 and film, which is darker, uses the range.

### What the vendor's levels leave uncorrected (2026-12-07)

Measured on our scans of 2026-12-07 (`local/scans/`, not in git). **[hw]**

- With `LINEGAIN` above full scale the 128 white lines are cut off at 65535
  (mean 65140 with the dark table applied, no noise), so every gain entry of
  the table is the same: the table corrects the dark level only. On film the
  light falls by 4 to 7 % from the middle of a window to its edges, the same
  profile as in the one white line taken at gain code 0, which is not cut off.
- The balance of the channels rests on the gain codes alone, in steps of about
  2 %: two scans of the same strip an hour apart differ by 3.5 % in red and by
  0.1 % in green and blue.
- A colour negative uses little of the range: film base 47000, 22000, 12800
  (red, green, blue), densest places 7500, 3000, 1650.

What `scan` does by default (not a vendor setting; `--vendor-levels` gives the
vendor's; the runs below were made with it as the flag `--flat`): `LINEGAIN`
0xc000, for film. The white
lines stay below full scale, so the table gets its gains; what the gain codes
no longer give, the table gives.

Run once with the vendor's `PIXELGAIN` as the level of the table, on the strip
of the two earlier scans put in the other way round: gain codes 27, 12, 22, white lines 47100 to 48000,
pass and return as always. The film base, which fell by 6 to 8 % towards the
edges of a window, now falls by 2 %. But the pictures came out darker, film
base 38700, 17800, 10650 against 47900, 21600, 12550: with the vendor's levels
open light is raised twice, by the gain codes to 1.25 of full scale and by the
table (white lines all 65535, level 0x14000) by 1.257 more. The level of the
same pictures, turned round and laid over each other (correlation 0.98 to
0.99), are 3 to 5 % brighter at both edges of the window than in the earlier
scans, relative to the middle, and 0.84, 0.87, 0.91 times as bright in red,
green and blue: the vendor's levels do not bring the three channels to the
same white (gain codes in steps, taken from the brightest four pixels). The
level of the table is therefore now `PIXELGAIN` x 1.25 (0x19000, 0x19000, 0x1a400; entries
about 2.2 x 0x4000, up to 2.9 at the ends of the line; the limit is 4).

Run once with that level, the strip the first way round again: gain codes 27,
12, 22 as before, film base 47100 to 49900, 21800 to 22900, 13100 to 13600 in
the six windows, nothing cut off. The same pictures against

- the first `--flat` scan (turned round): 1.249, 1.259, 1.24 times as bright
  in red, green and blue, for the 1.25 asked, and within 0.8 % of each other
  from one end of the line to the other, though every place of the film was
  seen by other pixels. The light is even and the channels keep their balance
  from scan to scan (the vendor's levels gave 3.5 % in red);
- the scan with the vendor's levels: 1.05, 1.10, 1.15 times as bright, the
  edges of the window 3 to 5 % brighter relative to the middle.

`scan --open-light` (not a vendor setting): `LINEGAIN` and `PIXELGAIN` both
0xc000, three quarters of full scale, for a pass over an empty holder. Run
once: gain codes 27, 11, 21 (the vendor's levels gave 47, 37, 43), offsets 28,
36, 32 for the dark lines and 44, 57, 50 for the pass; pass 202.8 s, holder back
15.4 s, six windows found at their places. In that pass:

- white lines 47100 to 47300 before the table, nothing cut off; open light
  49000 to 49450 in all six windows;
- across a window the level stays within 0.4 % (the table now does its work);
  what is left from pixel to pixel is 0.08 % rms, the same pattern in every
  window, worst pixel 0.4 %. No dead or hot pixel: in the dark lines no pixel
  is more than 84 counts from its neighbours;
- from the first window to the last (3 minutes) red rises by 0.07 %, green
  falls by 0.2 %, blue rises by 0.3 %: the lamp is steady;
- noise of a pixel at 49000: 470, 400, 440 counts (1 %), in the dark 44, 35,
  41 at these gains (73, 58, 70 at the vendor's). The noise grows as the
  square root of the light: about 12 000 electrons per pixel at open light, so
  about 240 in the densest blue of a negative. Analog gain does not change the
  ratio; more light per pixel (a longer line period, several passes, or
  averaging neighbouring pixels) does.

#### The green streak of the vendor's scans (2026-12-08)

The author's scans by QuickScan Plus of 2026-12-06 (38 frames, negatives as
16-bit TIFF) carry a streak along the whole frame, in the positive a light
green line. Measured in them and in our passes; nothing sent to the scanner.
**[hw]**

- In the vendor's scans green is 4.0 % below red and blue in ten rows of the
  picture, 395 to 404, in 30 of the 38 frames, and in rows 385 to 390 in the
  others (the frame is cut a few rows differently); red and blue are within
  0.5 % there. No other band of ten rows is beyond 0.45 %. (The mean of a
  row over blocks of 256 lines, green against the mean of red and blue, the
  ten rows against 30 on either side, the median over the blocks and over
  the frames.)
- On the sensor these are pixels 1343 to 1352, the green row alone. The one
  white line taken at gain code 0, which is not cut off, has green there
  3.9 % and 4.9 % below its neighbours in two scans, red and blue within
  0.4 %. What sits on those ten pixels (dust, a flaw of the filter) is not
  known; it is about 70 um wide on the film.
- The vendor's levels cannot see it: its 128 white lines are cut off at full
  scale, 64923 at those pixels against 64919 beside them, so the table gets
  the same gain there as everywhere. Our two passes made with the vendor's
  levels (`20261207-113606`, `20261207-123550`) have the streak as the
  vendor's scans do, 4.2 % in green.
- With our default levels the white lines stay below full scale and show it
  (43830 against 45825, 4.35 % down, in `20261208-flip-7200`), the table
  takes it out, and on film the ten pixels are within 0.04 to 0.13 % of
  their neighbours in every pass since `20261207-125411`. `--vendor-levels`
  brings the streak back.
- No dead or hot pixel in any of the passes. What is left along the holder
  with our levels is 0.2 % rms of the level, the worst pixels about 1 %,
  mostly in blue, and it goes more with the film than with the sensor (the
  streaks of two passes are alike 0.3 to 0.6 with the film the same way up,
  0 to 0.26 with it turned over). `tools/stripes.py` measures this and
  gives the factors that take it out; a colour of a pixel more than 5 % off
  is drawn from its neighbours instead. `tools/positive.py` applies it by
  default, `tools/cut.py` with `--destripe`.

### Longer exposure in the vendor driver (read 2026-12-07, not tried)

From `CScan::StartScan1`, `CAsic::AdjustTG` and `CAsic::SetSTEPNO`. **[mac]**

- The exposure of a line is the line period, `LPERIOD` (14000 in the pass).
  The chip class of this scanner has no `TGTIME` (its accessor always answers
  0). The exposure registers 0x8a to 0x92 are used for CIS sensors, and for a
  CCD only with `TGMODE` other than 0, which the vendor leaves at 0 for this
  model ("Exposure per colour" below).
- After the calibration, before the pass, `StartScan1` can lengthen it in two
  ways. Config `POSTTG` (per cent, here 100, 100, 100): `LPERIOD` x the
  smallest of the three / 100. Or, if config `MultiExposure` is not 0 (here it
  is 1) and the application asked for n extra exposures (a byte of the scan
  request): `LPERIOD` x (n + 2), logged as `Org_Exposure_LPERIOD` and
  `MultiExposure_LPERIOD`. Nothing else is measured again: gain codes, offsets
  and shading table stay as the calibration at 14000 left them.
- `StartMove` then calls `SetSTEPNO`, which takes the step period of the pass
  from the new `LPERIOD` (x ydpi / (MotorDPI << step select)), so the holder
  moves slower by the same factor; `LINESEL` is worked out from `LPERIOD` too.
- Whether QuickScan Plus ever asks for this is not known; no recording has it.
- `SetBUFSEL` (reg 0x2b) follows too: ((the periods of the table up to STEPNO
  + `LPERIOD`) / `LPERIOD`) lines x 31104 bytes, in units of 0x2000 rounded
  up. For the vendor's pass that is 0x10 and STEPNO 3, as recorded.

`scan --exposure N` (N = 2, 3, 4) does this with our levels:
`LPERIOD` 14000 x N for the pass only, the scan table with the step period x N
(quarter steps: 7000, 10500, 14000 ticks), STEPNO and FASTNO 2, reg 0x2b = 04,
and the level of the shading table divided by N, so that the pictures stay as
bright while each pixel gets N times the light. For N = 3 and 4 the gain codes
aim at half of full scale. It is for negatives: with the levels of
2026-12-07 the film base lets through 47, 22 and 13 % of the open light (red,
green, blue), and what lets through more than about 1 / N is cut off.

Run once with N = 2, 2026-12-07, on the strip of the scans before it **[hw]**:
pass 405.6 s (twice 202.8), holder back 15.5 s, six windows at their places,
nothing cut off. Against the scan with N = 1 made just before, same pictures
laid over each other (correlation 0.98 to 0.995):

- value = 1.00 to 1.01 x the value at N = 1, minus 450 to 530 counts. The
  sensor is linear at twice the exposure. The constant is the black level the
  vendor adds after the dark lines (`PIXELDARK`, 0x200 before the table): the
  table multiplies it by its gain like everything else, 2.1 to 2.3 here, so a
  pass carries about 1100 counts of black at N = 1 and half of that at N = 2,
  and more at the edges of the line than in the middle. By the offset codes
  the black level is raised by 485 to 511 counts before the table; the covered
  pixels of the pass read 500 to 530. With our levels the scan now leaves that
  step out (offsets of the dark lines kept for the white lines and the pass),
  so that black is what the dark table takes away; run 2026-12-07 18:29, the
  bars of the holder read 30 to 170 ("The scan with these dark lines on the
  scanner");
- the covered pixels read 24 counts (before the table) higher: little dark
  current;
- noise: the floor of the spectrum above 60 line pairs per mm is 1.19 to 1.26
  times lower. In even patches of the picture the noise falls from 3.3, 4.2,
  5.8 % to 2.7, 3.6, 5.0 % (red, green, blue) where the film is dense and does
  not change where it is thin: there the grain of the film is what is seen.

### Other resolutions in the vendor driver (read 2026-12-07; 300 dpi run once that day by `prescan`)

From `CScan::SetScanParam`, `StartScan1`, `SetScanBuf`, `StartMove`,
`CAsic::SetSTEPNO`, `SetBUFSEL`, `LinePixels`. **[mac]**, **[cfg]**. No
recording has a pass at anything but 3600 dpi. The pass at 300 dpi and
exposure 1 ran on the scanner once (`prescan`, see "Prescan and the scan frame
by frame on the scanner"); 600 to 1800 dpi have not been sent.

- The config has two register sets per film type and colour mode, `300` and
  `3600`, and both include the same block (`Speed2`): the driver takes the
  smallest key that is not below the resolution asked. So every resolution
  runs with the registers of the recorded pass; `MinDpi` is 300,
  `TPAPreviewDPI` 600.
- Across and along are separate. Along the holder any resolution goes: it
  only sets the speed of the holder. `SetSTEPNO` gets the resolution along and
  cuts the scan table off at `LPERIOD * ydpi / (MotorDPI << step select)`
  ticks: 583 at 300 dpi (24 half steps a line, 4288 half steps/s; fast moves
  run at 4800), 7000 at 3600. STEPNO and FASTNO (regs 0xa4/0xa5, 0xaa/0xab)
  are the steps up to the first of that period: 140 at 300 dpi, 41 at 600, 21
  at 900, 13 at 1200, 7 at 1800, 3 at 3600 as recorded. `SetBUFSEL` (reg 0x2b)
  follows as for a longer exposure: 0x39 at 300 dpi with whole lines.
- Lines (LINCNT, regs 0x25-0x27; `SetScanBuf`): the area (`AreaPage`, 72000
  units of 1/7200 inch) at the resolution along, plus twice `LineSpace` at that
  resolution and one, plus `DiscardLine` = 54 thousandths of an inch:
  36000 + 25 + 194 = 36219 at 3600 dpi, as recorded; 3019 at 300.
- `StartMove` would first move the holder back by the way the ramp takes and
  by `DiscardLine`; with the holder at its start that distance is negative,
  `MoveCarriage` refuses, and the driver only writes the fast table again:
  that is why the recorded pass has both tables and no move before it. At a
  lower resolution the ramp is longer (140 steps in 0.08 s at 300 dpi), so the
  picture comes about 8 lines of 300 dpi late (0.7 mm); worked out from the
  table, not measured.
- Across, the sensor gives 7200 / `SensorSpeed` (2) = 3600 dpi, and the driver
  takes the largest of the divisors 1, 2, 3, 4, 5, 6, 8, 10, 12, 15 that still
  gives the resolution asked. The pixel window (STRPIXEL, ENDPIXEL) stays in
  sensor pixels; DPISET (regs 0x2c/0x2d) = resolution across x 1200 / 3600:
  1200 at 3600 dpi as recorded, 100 at 300. A line is then
  (ENDPIXEL - STRPIXEL) x DPISET / 1200 pixels. How the shading table and the
  calibration scans go with a smaller DPISET has not been read.

`scan --dpi N` (300, 600, 900, 1200, 1800; `optiscan/scan.py`) uses the part
along the holder only: scan table, STEPNO/FASTNO, reg 0x2b and LINCNT by the
arithmetic above, half steps as the vendor has them, everything else the
recorded pass. A line keeps its 5184 pixels, so calibration, shading table and
line format are the proven ones; `optiscan/frames.py` and `tools/positive.py`
average 3600 / N pixels across to make the pixels square (which also takes the
noise down). The three sensor rows lie N / 300 lines apart. With the line
period unchanged a pass takes N / 3600 of the time: 17 s at 300 dpi and
exposure 1, 34 s at the default exposure. On the scanner: 300 dpi at exposure 1
once (17.0 s, by `prescan`); the other resolutions and 300 dpi at the default
exposure not yet.

### Prescan and a second scan (written 2026-12-07, each run once that day)

`optiscan/meter.py`, `python -m optiscan prescan | meter`. `prescan` and a second
scan after it (`scan --after-pass --plan`) ran on the scanner once, see "Prescan
and the scan frame by frame on the scanner".

What a pass can be given, from what is known so far:

- one exposure for the three colours (the line period; one lamp). The chip
  can expose each colour for its own time, but the vendor does not switch
  that on here, and whether the sensor has it is not known ("Exposure per
  colour" below);
- gain codes, which do not change the noise: the dark noise grows with the
  gain (44, 35, 41 counts at codes 27, 12, 22; 73, 58, 70 at 47, 37, 43: 1.66
  times, the gains differ by 1.70). They only decide where the converter runs
  out;
- the level of the shading table, which is arithmetic in the chip.

So a prescan can settle one number, the exposure. `prescan` is `scan --dpi 300
--exposure 1 --keep` with the default levels, then the measure: per window and
colour the 99.9th percentile (the thinnest place), the median and the 0.1th
(the densest), 4 % of the window left out at each end and every sixth pixel
taken. A sample is the share of the open light times the level of the table,
so at exposure N the converter sees sample / level x N x the level of the gain
codes (3/4 of full scale up to 2, half above); the longest N that keeps the
thinnest place below 0.9 of full scale is named.

On the stored passes of 2026-12-07 (3600 dpi, same strip): thinnest place
47600 to 50500, 21600 to 22800, 12600 to 13100 in the six windows, so 0.70 to
0.74 of the converter's range in red at exposure 2 and 3, 0.93 to 0.99 at 4,
with green at 0.33 and blue at 0.19 of what red takes: the strip takes 3, and
every frame the same, because the thinnest place of each window is the clear
film at the edge of the frame, not the picture. On this film red decides and
blue gets a quarter of the light red gets; only a bluer light would change
that. Where the sensor itself runs out is not known: it is linear at 2.

A second scan without a new load: the state a pass leaves differs from the one
the load leaves in reg 0x02 (30 for 1c), reg 0x03 (20 for 00 or 30) and the
feed-finished bit of reg 0x101 (f8 for d8). The scan set-up writes 0x02 and
0x03 first. `scan --after-pass` and `prescan --after-pass` send the transfers
of a first scan from that state and accept reg 0x101 with the feed-finished
bit set or clear wherever a first scan reads it clear (which transfer clears
it is not known; the load's back move ends with it clear, the pass's return
with it set). The calibration that comes first runs with motor power off.

The vendor driver calibrates before every scan, a second one too **[mac]**:
`CScan::Calibration` has a short cut ("direct scan": lamp type 1, same source,
resolution, width and depth as the scan before) that would leave the
calibration out, but in this build the flag is cleared right before it is
looked at, so the whole calibration always runs. So a second scan of the
vendor's would send what `--after-pass` sends; no recording shows one.
`prescan --after-pass` and `scan --after-pass` without `--plan` have not been
run.

### An exposure between the whole ones (written 2026-12-09, run once that day by `frametest`)

The vendor's MultiExposure is a whole number. Nothing in its arithmetic needs
that: the line period, the step period of the scan table, STEPNO, BUFSEL and
the level of the shading table all follow from the line period
(`scan.exposure_ticks`, `scan.divided`). An exposure such as 2.5 is taken as
the nearest line period that is a multiple of 16 ticks (2.5 gives 35008 ticks,
2.5006 of the vendor's), so that the step period stays a whole number of ticks
for a line in eighth steps at 3600 and 7200 lines per inch and the holder
moves exactly a line per line. The whole exposures give the periods they
always gave. The dark lines at the line period of the pass are taken for the
number in between as for a whole one (`dark-lines-exposure-2.5.bin`).

On the command line: `scan --exposure 2.5`, `scan --plan ... --exposures
2.5,3,3,...`, `frametest --exposures 2,2.5,3,3.5`. The editor still offers 1,
2 and 3. What the sweep of 2026-12-07 showed is only that LPERIOD holds
between the whole periods with the motor off; a pass with the motor at such a
period has not been made. To read from the first trial (`frametest` with
whole and in-between exposures of the same lines): the level against the
exposure, the shift along the film between the passes, and the noise.

The trial (2026-12-09, `frametest --after-pass --exposures 2,2.5,3,3.5,4,4.2`,
`local/scans/20261209-fraction-frametest`, gain codes 0,0,0, started from the
state a whole pass leaves): all six passes ran and the holder came home after
each. The passes took 17.9, 22.4, 26.9, 31.4, 35.9 and 37.7 s for 1600 lines,
in proportion to the exposure. The dark lines at the period of the pass rise
evenly with it (+2.2 counts at 2, +3.6 at 2.5, +4.8 at 3, +5.9 at 3.5, +7.2
at 4, +7.5 at 4.2, red). Against the pass at 2 every other pass lies 0 lines
and 0 pixels off (likeness 0.984 to 0.997), the in-between ones no worse than
the whole ones. The level, which the table should hold, rises by 0.7 % at
2.5, 1.1 % at 3, 1.7 % at 3.5 and 2 to 2.6 % at 4.2: the same slow rise the
whole exposures showed on 2026-12-07, with nothing particular to the numbers
in between. Nothing was cut off up to 4.2; the thinnest film of this frame
reads red 46600 where the converter ends at 55000, so red has room up to
about 4.9 here. Not tried: a whole pass and a pass at 7200 at such a period,
and the pass at sensor speed 1.

### Frame by frame (written 2026-12-07, run that day by `frametest` and once by `scan --plan`)

`optiscan/framescan.py`, `scan --plan`; `optiscan/preview.py`. `scan --plan` ran on
the scanner once, six frames at exposure 3 (see "Prescan and the scan frame by
frame on the scanner"); `tests/test_framescan.py` runs it against a model of
the scanner. The sequence under it (one calibration, then per pass a
move to the lines, the pass and the holder's return) ran on the scanner once,
eight passes over the same lines, see "The frame test on the scanner".

What the prescan gives, tried on a stand-in made from the stored pass of
2026-12-07 13:25 (every twelfth line, averaged): `preview.png` (the six frames
turned positive roughly, 2582 x 290, in 2 s), `prescan.json` with the levels
and the plan, and the table on the terminal.

What the numbers of that strip say about an exposure for each frame:

- The thinnest place of every picture is clear film, as thin as the gaps
  between the frames: the deep shadows of the scenes. 10 to 14 % of frames 1,
  3 and 4 and about 1 % of frames 2, 5 and 6 lie within 10 % of the film base.
  So the longest exposure that cuts nothing off is the same for every frame,
  3 (red at 0.70 to 0.74 of the converter's range with the gain codes at half
  scale; 0.93 to 0.99 at 4), and it is the film base that sets it, not the
  frame.
- A frame gains from a longer exposure only where it is dense, and only if
  its thin places are let go or taken from a second, shorter pass of the same
  frame. At exposure 6 the share of the picture past the converter's range
  would be 52, 13, 32, 52, 7, 13 % in the six frames, at 8 it is 70, 33, 54,
  66, 18, 49 %. Putting two passes of a frame together is not written.
- The meter leaves out lines that are clear film from side to side (a gap
  between two frames inside the window); on this strip it found none.

The sequence: scan set-up and the whole calibration once, gain codes aiming at
half of full scale; then per frame the shading table again if the exposure
changed (its level divided by the exposure), lamp on, a fast move, the pass,
the chip's own return.

- The move is the forward move of the holder load with the fast table of a
  scan (the quit move's): `02 = 18`, `ae = 00`, `af = ff`, FEEDL, the table to
  both addresses, `0f = 01`. FEEDL = first line x 2 - 510: `CAsic::MoveCarriage`
  counts 1/7200 inch, which is a half step, and takes the 255 ramp steps of
  each end off (one inch gives the recorded 6690). `CScan::StartMove` moves the
  holder so before a scan that does not begin at the start **[mac]**; no
  recording has it. A frame's pass begins 200 lines before its window and ends
  200 after it, plus the 24 lines of the colour rows.
- The pass is the pass of `scan` in quarter steps with LINCNT of the frame.
- Not known: what reg 0x101 reads away from the home sensor with a scan set
  up (the load's forward move ends with f0, lamp off; the run expects f4 and
  then accepts the feed-finished bit either way), what reg 0x100 reads there
  (not compared), and whether the chip's return (AGOHOME) from the middle of
  the holder ends at the home sensor as it does from the far end. If reg 0x101
  is not f8 after the return, the run ends with the motor stopped and says
  whether the holder is at the sensor.
- Exposures 6 and 8 are there for dense frames (line period 84000 and 112000
  ticks, a quarter step every 8.4 and 11.2 ms): by the arithmetic of 2 to 4;
  run only by `frametest` (6, with gain codes 0, 0, 0), 8 never.

### A preview frame by frame

Written 2026-12-10, not the vendor's; run once on the scanner (below). `FramePasses(..., dpi=300)` makes every pass of a
scan frame by frame the quick pass of a preview (half steps, the line count and the motor table of `scan --dpi 300`)
over one frame, with the frame's exposure; the fast move before it, the chip's return after it, the one calibration
and the dark lines per exposure are those of the scan frame by frame at 3600 dpi. The editor's Preview uses it once a
first preview has found the frames: each ticked frame at the exposure of its row, with the OptiScan passes where
ticked, joined as in a scan.

`framescan.preview_start` places a pass so that its first line is a given line of the first preview: a pass loses
`scan.ramp_lag` lines to its ramp (8.3 at 300 dpi and exposure 1, 1.15 at 3.3, 0.15 at 12; 1.8 at 3600 dpi), so the
move of a longer exposure ends up to 98 lines of 3600 dpi earlier. Arithmetic only: where the lines really fall is
to be read from the first run. Each pass takes 32 lines of the preview around the frame's window (16 in the first run).

What the run on the scanner has to show: that a pass at 300 dpi starts after a fast move from the middle of the
holder, that the chip returns the holder from there, that 300 dpi works at an exposure above 1, and whether the
frames lie on the lines of the first preview.

Run once on the scanner, 2026-12-10 09:17, from the editor (`local/scans/20261210-091754` on the preview
`20261210-091702`): frame 1 at 3.3, 5.5 and 12, 458 lines each, the passes 8.6, 14.2 and 30.9 s, each move 1.55 s,
the returns 4.1 to 4.8 s, `0x101 = f8` after it; 92 s in all. The pass starts after the move, the chip returns the
holder, 300 dpi works at these exposures. The picture of the pass at 3.3 lies 13 lines of 300 dpi later than the
first preview has it (correlation 0.98; the levels 1.03 to 1.04 of the first preview's, the shading table being
made for each exposure): `preview_start` is off by that much at 3.3, and its arithmetic is not corrected, one
exposure being all that is known (the passes at 5.5 and 12 were not kept). Since then each pass takes 32 lines
around the window, the editor puts a frame where its picture matches the preview before it
(`app/scanner.py`, `late_lines`, 24 lines either way) and writes the lines found to `scan.json` as `late_lines`,
which is where the lag at other exposures can be read. The three passes were not joined in that run: the join
(`tools/merge.py`) looks for the shift in blocks of 200 lines after 100 skipped, and a pass of 458 lines has one
such block where three are asked. For passes at 300 dpi the editor now sets blocks of 64 lines, 24 skipped, a
search of 24 lines (`PREVIEW_JOIN`); on the stored pass of the simulation three passes join, on the scanner this
has not run.

A second run, 2026-12-10 09:33 (`local/scans/20261210-093347` on the preview `20261210-093306`), several frames:
the three passes of frame 1 (3.3, 5.5, 12; 490 lines each) came in, then the first pass of frame 2 (exposure 3.2 or
3.4) stopped with "pass: no data after 1 s" (`wait_data`, the vendor's limit for the first data). The move before
it had ended as every move (`0x101 = f4`). Five minutes later, before the scanner was switched off, `0x101` read
`c5`: motor bit set, buffer empty, neither "feed finished" nor "scan finished", the loader sensor clear; the stop
sent on the abort had not cleared the motor bit. The cause is not known. What this pass had that no pass run before
it had: a shorter exposure after a longer one in the same run (3.2 after 12), and a pass at 300 dpi over a frame
other than the first. The cold start after off and on brought the holder an inch outwards and not out of the
scanner (it had stopped at frame 2).

The three files of frame 1 were left on the disk. Against the first preview their pictures lie 12, 13 and 14 lines
late (3.3, 5.5, 12), the moves having gone 7.0, 7.7 and 8.0 lines short of 12 x row by the arithmetic of the ramp
lag: sent to 12 x row a pass would be 5.3, 5.6 and 6.3 lines late. `preview_start` now adds 4.9 + 0.115 x exposure
lines instead (`PREVIEW_LATE`); not run on the scanner.

A preview frame by frame is laid over the preview before it (the first one, or the last made frame by frame from
the same frames, `scan.json` names it as `of`): the frames left out stay as they were, and the cut has every frame
of the holder.

### Prescan and the scan frame by frame on the scanner (2026-12-07 20:23)

One load, a strip of colour negative in the holder (not the strip of the
passes before), then `prescan` and `scan --after-pass --plan` on its plan.
Both ran to the end at the first try. `local/scans/20261207-202305-prescan`,
`local/scans/20261207-202453`. **[hw]**

`prescan`:

- 3019 lines of 3019 in 17.0 s, the holder back 15.5 s after the last data;
  gain codes 27, 12, 21. After it 0x02 = 30, 0x03 = 20, 0x101 = f8 as after
  any pass (0x35 read fb for the 7b it had after the start; not followed up).
- The six frames were found. Their first lines are 304, 751, 1199, 1647, 2095,
  2542; the 3600 dpi pass of 18:29 has the windows at 3533, 8910, 14286,
  19655, 25022, 30384, a twelfth of which is 9 to 10 lines of 300 dpi less.
  `ramp_lag` gives 8.3 less 0.15. The film was another one, so the two are
  not the same edges; the frame passes below place the lag better.
- Film base 0.476, 0.213, 0.116 of open light; thinnest place of the six
  windows 46300 to 48700, 20800 to 21800, 11900 to 12500; exposure 3 for every
  frame, as on the strip before.

`scan --after-pass --plan` with exposures 3, 3, 3, 3, 3, 3:

- The second scan without a new load works: set-up, the whole calibration and
  the passes ran from the state the prescan left, every reply accepted.
- Gain codes 7, 0, 0 (aim: half of full scale). Dark lines at exposure 3:
  +5.1, +4.4, +3.6 counts against exposure 1; that scan took 2.23 s (2.15 if
  the line period held).
- Passes of 5537, 5537, 5537, 5525, 5513, 5513 lines, 92.6 to 93.1 s each;
  the move to the frame 1.6, 3.8, 6.0, 8.3, 10.5, 12.8 s; the holder back 4.1
  to 15.3 s after the last data. About 12 minutes in all. The chip's return
  from the middle of the holder ended at the home sensor each time (0x101 =
  f8 afterwards).
- Where the picture lies in its pass (lines whose green mean is above 1000):
  217 to 226 lines of holder bar before it and 203 to 219 after it, for the
  200 planned at each end plus the colour rows. So the prescan's lines turned
  into lines of 3600 dpi land within about 25 lines, two lines of 300 dpi,
  and the margin of 200 is enough.
- Levels: nothing at full scale in any colour; the clear film reads 48100 to
  50700, 21700 to 22800, 12300 to 12800 (99.9th percentile), the level of the
  prescan, as the table's level divided by the exposure should give. The
  pictures were not looked at.
- `quit` afterwards: move 0.915 s, the holder came out.

### Exposure per colour (read 2026-12-07, tried once that day)

With one exposure for the three colours a colour negative fills the
converter unevenly: the film base lets through about 0.48, 0.22, 0.12 of open
light (red, green, blue; strip of 2026-12-07), red sets the exposure, and
blue gets a quarter of the light it could take. Gain codes do not help (the
noise grows with them). The chip has a way to expose each colour for its own
time. From `CAsic::AdjustTG`, `CScan::StartScan1`, `CAsic::MinTG`,
`CGL126::TGMODE`, `CGL126::EXPR`, `CGL126::EXPDMY`. **[mac]**

- `TGMODE` is bits 6 and 7 of reg 0x17 (the vendor's value of the register is
  0c: `TGMODE` 0). `EXPR`, `EXPG`, `EXPB` are three bytes each at 0x8a, 0x8d,
  0x90; `EXPDMY` is two bytes at 0x88 (the vendor's tables write 0005).
- `AdjustTG` with `TGMODE` 0 scales `LPERIOD` alone (the branch this model
  takes). With `TGMODE` other than 0 and a CCD: exposure of a colour = its
  present exposure (`LPERIOD` - its register) x per cent / 100; new `LPERIOD`
  = `MinTG` + the longest of the three; each register = `LPERIOD` - the
  colour's exposure. So a colour is exposed for the line period less its
  register, and no register is below `MinTG` = (0x1580 << `DPIHW`) / sensor
  speed = 5504 here. With `TGMODE` 2 it also writes `EXPDMY` = `MinTG` / 256.
- `StartScan1` goes this way when config `MULTITG` is above 2 (or above 0
  with a flag of the scan): `LPERIOD` += the largest of the three registers,
  `TGMODE` = `MULTITG` % 2. Here `MULTITG` is 0 and `POSTTG` 100, 100, 100.
- The driver's `_TGMODE` does nothing for chips whose number is below 0x607.
  This scanner's is not below: the same test in `StartScan1` picks between a
  16-bit and a 24-bit `LPERIOD`, and the recordings write three bytes.

Not known: whether this sensor has a shutter per colour at all and whether
the board wires it. That the vendor's config leaves it off says nothing
either way (the trial below found that it has one). The trial that tells,
`calibrate --channel-exposure R,G,B` (`optiscan/calibrate.py`, run once): right
after the vendor's white line
(unit gain, motor power off) the registers are set for the given per cent
with the line period left at 14000, so that nothing can run past full scale,
`17 = 4c`, one more white line, then `17 = 0c` and the registers back to 0.
With a shutter the line comes out at 0.607 x per cent / 100 of the first in
each colour, without one at 1 (at the time of the trial the code wrote the
three registers in the wrong order of colours; see the trial). `optiscan meter` and `prescan` print the per cent
that would bring the film base of the three colours to one level (24, 54, 100
for that strip: blue would get 4.1 times the light, green 2.2 times).

If the sensor has none, what is left with this lamp is a pass per colour,
each with its own line period, one channel taken from each.

#### The trial on the scanner (2026-12-07 18:51)

`calibrate --channel-exposure 24,54,100` after `start` and `load`, empty
holder, lines in `local/captures/calibrate-20261207-185145-tg`. One line with
one set of values. **[tried]**

The command wrote 11961, 9413, 5504 to 0x8a, 0x8d, 0x90 and printed the
level of the whole line against the vendor's white line: 0.593, 0.862, 0.969.
That mean mixes two parts of the line and tells nothing. Pixel by pixel:

| channel | register written for it | level against the vendor's line | step at pixel |
|---|---|---|---|
| red | 11961 | 0.594 all along | none |
| green | 9413 | about 1.0 before the step, 0.305 after | 918 |
| blue | 5504 | 1.1 falling to 0.86 before the step, 0.131 after | 3431 |

- The sensor has a shutter per colour and the board wires it: each channel
  comes out at its own level.
- The registers are in the other order of colours than the code assumed. The
  levels 0.594, 0.305, 0.131 are near the 0.607, 0.328, 0.146 of the three
  registers 5504, 9413, 11961: the register at 0x8a is blue's, the one at
  0x90 is red's (in the order of channels of our data).
- Each level is below (period - register) / period by 0.013 to 0.023, that
  is 180 to 320 counts of the period of 14000.
- The pulse of two channels fell inside the readout of the line. Taking the
  step to stand where the register is (9413 at pixel 918, 11961 at pixel
  3431), the 5184 pixels are read from about count 8480 to count 13740 of
  the period, 1.01 counts a pixel. The register 5504 is before the readout
  starts, and that channel is even all along.
- In the line with the steps the covered pixels 1 to 30 of green and blue
  read 24000 to 28000 in place of 50 to 100, and one pixel at each step
  reads far above its neighbours (39452, 35754).
- What the pixels before a step hold (near the vendor's level, not the
  shortened one) is not explained.

What follows, not tried: at the vendor's line period a register must stay
below about 8480 to keep its pulse out of the readout, so a channel can be
exposed for 0.39 to 0.607 of the period, and two channels can differ by 1.5
times at most; the film base wants 4.1 times between blue and red. Where the
readout sits in a longer period is not known. If it stays at the same counts
from the start of the line, a period of 28000 leaves any register from 13740
up free.

The scanner was left as after a plain `calibrate` (`0x01 = 02`, `0x02 = 00`,
`0x03 = 20`, `0x101 = d8`); the two dark lines after the trial line read as
usual.

After the trial the command was changed (2026-12-07): it
writes blue's register at 0x8a and red's at 0x90, says before sending
anything which registers are inside the readout (8480 to 13740, the estimate
above), and prints the level against the vendor's line in eight sections of
the line in place of one number. On the line of this trial the sections read
0.594 all along in the first channel, 1.007, 0.521, then 0.305 in the second,
1.107 falling to 0.876, 0.317, then 0.131 in the third.

#### The trial again, registers before the readout (2026-12-07 19:08)

`calibrate --channel-exposure 70,100,100` with the changed command, empty
holder, lines in `local/captures/calibrate-20261207-190837-tg`. Registers for
red, green, blue 8053, 5504, 5504, all below 8480. One line. **[tried]**

| channel | register | expected | level against the vendor's line, eight sections |
|---|---|---|---|
| red | 8053 | 0.425 | 0.409 to 0.410 |
| green | 5504 | 0.607 | 0.595 to 0.597 |
| blue | 5504 | 0.607 | 0.594 to 0.595 |

- No step in any channel; the covered pixels read 47, 78, 77 against 41, 80,
  80 in the vendor's line.
- The channel given the shorter exposure is the one that came out shorter:
  the order of the registers (blue's first) holds.
- A register of 8053 is before the readout, as the estimate of 8480 said.
  How close to 8480 a register may come was not tried.
- Each channel is below (period - register) / period by 0.011 to 0.015, about
  170 to 210 counts of the period, as in the first trial.

So at the vendor's line period the exposure of a channel can be set between
0.39 and 0.607 of the period without harm to the line. Where the readout sits
in a longer line period is the next thing to find out; the command has the
vendor's period fixed and cannot try it yet.

After this run reg 0x33 read 2e, after the first trial 0e; the other
registers were as after any `calibrate`. What bit 5 of reg 0x33 says is not
known.

### Planned (2026-12-07, not written)

Colour and noise by what the scanner itself can do:

1. Dark lines of the calibration at the line period of the pass: written,
   see "Dark lines at the line period of the pass" below.
2. Lamp drift over a pass, measured from stored passes: dropped
   (2026-12-07). In the pass over an empty holder the lamp was steady.
3. Two passes of a frame, a short and a long exposure, joined: the long one
   wherever it stays inside the converter's range. Waits for the trial of the
   exposure per colour and for a check on the scanner that two passes of a
   frame fall on the same pixels.
4. One driver for the OpticFilm 135 and the 135i (`07b3:1436`), if it can be
   done (backlog, 2026-12-07). The vendor's driver is one binary for both and
   their settings files share the register tables; what the 135i adds is
   listed in "The 135i in the vendor driver of 2025" below. Nothing of the
   135i can be tried here: there is no 135i to try it on. Written
   2026-12-07, the groundwork only (`optiscan/models.py`): the driver finds
   either model on USB and names it in `status`; on a 135i every other
   command stops before its first transfer and the transport refuses writes,
   with no switch to lift that, since each sequence here is the one recorded
   from a 135. `models.resolve` works out the registers and named settings
   of a mode from the vendor's settings file; for the 135 it gives the
   start-up tables and the scan-mode table of the recordings (but for what
   the driver itself changes: bit 5 of reg 0x0b and the cleared exposure
   registers), and the same reading of the 135i's file is what the
   differences in `models.py` are checked against (`tests/test_models.py`;
   those tests need the vendor's files, which are not in the repository).
   Left for when there is a 135i and a recording of it: its motor tables
   (`Motor/Curve` 30, 2500, 180), its levels, the start and load of its
   holder, the infrared pass.

### Trials on the scanner, in order (planned 2026-12-07; all six run that day, trial 3 twice)

The aim: for each channel the shortest exposure that still buys noise, with
the gain code that suits it, in place of one exposure and one calibration for
all three. Every run needs the owner's consent for that step, QuickScan Plus
closed, and the state the command checks for itself. Each trial says what the
next one is worth.

1. `sweep --gains 0,0,0 --gains 27,12,22 --gains 50,50,50`, after `start` and
   `load`; no motor, no film needed, half a minute. Then
   `python3 tools/sweep.py <directory>`. Read from it:
   - the time of a block against 0.72 s x period / 100: does `LPERIOD` hold
     with motor power off. If not, the dark lines of trial 2 are taken at the
     vendor's period whatever is written, and that code has to go;
   - level per unit at codes 0, 0, 0: where it leaves 1.00. At 65535 it is
     the converter's end and unit gain gives all the range there is; below
     65535 with the noise falling a pixel is full, and the longest exposure
     of a channel is set by that level, not by the range;
   - S/N at the same period for codes 0, 0, 0 and 27, 12, 22: the same if the
     gain code does not matter at that light;
   - dark noise / gain (1, then 1.56, 1.19, 1.41, then 3.0 for code 50): the
     same in all three rounds if the converter adds no noise of its own. If
     it is higher at code 0, a weak channel gains from a higher code;
   - e/count: the electrons at each level.
   The lit blocks at code 50 are cut off and say nothing.
   Afterwards the scanner is switched off and on.
   Run 2026-12-07: `LPERIOD` holds, the gain code changes nothing in the
   noise, a pixel is full near 50000 counts at unit gain; see "The sweep on
   the scanner".
2. `scan` with film at the default exposure 2, after `start` and `load`: the
   dark lines at the line period of the pass. Read: the rise of the dark
   level the command prints and the time of the second dark scan (1.43 s if
   the period held), the pass as before (405.6 s, six windows), covered
   pixels and the bars of the holder nearer to zero than in the scan of
   2026-12-07 13:25.
   Run 2026-12-07 18:29: all as expected; see "The scan with these dark
   lines on the scanner".
3. `calibrate --channel-exposure 24,54,100`, after `start` and `load`; no
   motor. Read the ratio it prints: 0.146, 0.328, 0.607 with a shutter per
   colour, 1 without. With a shutter, all three channels get their exposure
   in one pass; without, a pass per channel.
   Run 2026-12-07 18:51: the sensor has a shutter per colour, the registers
   are in the other order of colours, and the pulse of two channels fell
   inside the readout; see "The trial on the scanner" under "Exposure per
   colour". Run again at 19:08 with 70,100,100 and the order put right: even
   lines at 0.41, 0.60, 0.59 of the vendor's.
4. `frametest`, after `start` and `load`, film in the holder, about 9
   minutes; only if trial 1 found the sensor linear well past the level a
   film base reaches at exposure 4. Then `python3 tools/frametest.py
   <directory>`. Read from it:
   - cut per pass: the longest exposure of each channel with nothing cut off
     (expected 4, 6, 12);
   - level against pass 1: 1.000 while the sensor is linear on film;
   - shift of the pairs: (0, 0) and equally alike moved or not, if two passes
     fall on the same pixels. That decides whether passes can be joined (one
     per channel, or a short and a long one);
   - the last table: per channel the shortest exposure within 10 % of the
     lowest noise. That is the exposure to use; a longer one costs time and
     gives little (where "x sqrt" falls below 1 the grain of the film is
     what is seen).
   Run 2026-12-07 19:15, 7 minutes: red is cut at exposure 6, green at 12,
   blue nowhere; the noise stops falling at about 6; two passes of the same
   lines are 1 to 3 lines apart. See "The frame test on the scanner".
   First time on the scanner for the move to a frame, a pass over part of
   the holder, the chip's return from there and exposures above 2: listen to
   the motor, above all at exposure 12 (a quarter step every 16.8 ms). If
   trial 1 shows that the converter adds noise, once more with
   `--gains` that bring the film base of each channel under the top of the
   range at its exposure.
5. `calibrate --sensor-speed 1` and `python3 tools/sensorline.py`: 7200 per
   inch across or not ("Sensor settings the vendor does not use"). Run
   2026-12-07 19:30: 10368 pixels at the level of the vendor's line, the
   even ones pixels the vendor's line does not hold ("Sensor speed 1 on the
   scanner").
6. `scan --dpi 7200`: twice the lines along the holder. Started once
   2026-12-07 19:37 with no film in the holder and cut short with the power
   button after 2912 lines (`local/scans/20261207-193717`, not looked at);
   not run to its end. Run whole with film 19:46: 72437 lines in 811 s at
   the default exposure 2, six frames; above what 3600 lines per inch hold
   the pass has noise only ("The pass at 7200 lines per inch on the
   scanner").

What is written once 1, 3 and 4 are known: the scan that gives each channel
its exposure and gain code (one pass with the chip's exposure per colour, or
a pass per channel joined), and a prescan that picks them for the film in
the holder.

### Dark lines at the line period of the pass (written 2026-12-07, run once that day)

The vendor's dark lines are taken at its own line period (`CAL_DARK` does not
write `LPERIOD`, which the scan set-up leaves at 14000), while our passes run
at 2 to 8 times that, and the dark current of a sensor grows with the
exposure. All that is measured so far: in the pass at exposure 2 the covered
pixels read 24 counts (before the table) more than at exposure 1 **[hw]**.

`Scan._dark_lines` in `optiscan/scan.py`, not a vendor sequence. For an exposure
above 1 the calibration goes:

- lamp off, the vendor's dark lines and the dark table, as always;
- for the exposure of the pass (frame by frame: for every exposure of the
  plan, shortest first) the dark scan again from its set-up: the clock block,
  `CAL_DARK`, the same offsets, then `7d 7e 7f` = 14000 x exposure, 128 lines
  with motor power off (`02 = 00`, `01 = 03`), read in one piece with the time
  limit raised by the length of the scan, then `7d 7e 7f` = 14000 again;
- lamp on, the white lines at the vendor's period, as always. The chip
  returns them less the vendor's dark table, so the gains of the table are
  what they were;
- the table for a pass: dark of its exposure, gain from those white lines.

At exposure 1 nothing is added and the transfers are the vendor's. Tested
against the model of the scanner in `tests/test_framescan.py` only.

What a run will show: the commands print what the dark lines of each exposure
read above the vendor's per channel, and how long each dark scan took. 128
lines take 0.72 s x exposure plus about 0.06 s: `LPERIOD` does set the line
period of a scan with motor power off ("The sweep on the scanner",
2026-12-07 **[hw]**; `CAsic::SetSTEPNO` ties the step period to it for the
pass alone). The same run found no rise of the dark noise from 1 to 2.5
times the vendor's period. The blocks are stored as
`dark-lines-exposure-N.bin` beside `dark-lines.bin`.

#### The scan with these dark lines on the scanner (2026-12-07 18:29)

`optiscan scan` with film at the defaults (our levels, exposure 2, quarter
steps) after `start` and `load`; `local/scans/20261207-182902`. First run of
the added dark lines, and the first pass without the vendor's black level
(`PIXELDARK`), which the scan of 13:25 still had. **[hw]**

- Gain codes 27, 11, 21, offsets 26, 35, 32 for the dark lines and the pass.
- The second dark scan took 1.49 s (1.43 s + 0.06 s). Its lines read 2.7,
  1.8, 2.0 counts (red, green, blue) above the vendor's dark lines over the
  open pixels, and 15.7, 10.5, 11.5 counts over the covered pixels 2 to 28
  (577.0, 653.5, 701.9 against 561.3, 643.0, 690.4), before the table.
- The pass: 405.6 s, 36219 lines, six windows, holder back 15.5 s after the
  last data, then 0x01 = 22, 0x02 = 30, 0x03 = 20, 0x101 = f8. The quit move
  took 0.915 s; after it 0x02 = 18, 0x31 = 77, 0x32 = 9f, 0x33 = 8e,
  0x101 = f8.
- Black in the pass against the scan of 13:25: the bars of the holder read
  30 to 170 on average (red 63 to 173, green 29 to 64, blue 28 to 46) where
  they read 590 to 770; the covered pixels have a median of 59, 31, 19 where
  they read 2199, 2111, 2051. Nearly all of that is the black level left
  out; the added dark lines move the table by a few counts, and these two
  scans cannot tell the two apart.
- Black now meets zero: on the bar between the second and the third window
  12, 28 and 38 % of the samples are 0, of the covered pixels about 40 %.
  Inside the six windows no sample is 0 (lowest 0.1 % of a window: 888 or
  more) and none is at full scale (highest 53366).
- Red on the bars stays above blue; whether that is light next to the
  windows was not looked into.

### Gain codes against exposure: two trials (written 2026-12-07, both run that day)

The gain codes do not change the ratio of signal to noise at a given light
("What the vendor's levels leave uncorrected": the dark noise goes with the
gain), but they set how long a line can be exposed before the converter's
range ends. At code 0 open light at the vendor's line period reads about
0.48, 0.63, 0.53 of the range (red, green, blue; from the codes 27, 12, 22
that bring it to 0xc000), and a colour negative lets through about 0.48,
0.22, 0.12 of that, so at unit gain the film base would fill the range at an
exposure of about 4, 6 and 12 to 14 times the vendor's: 2, 3 and 6 to 7 times
the light of the present pass (exposure 2 for all three). Worked out, not
measured. Not known: whether a pixel of the sensor runs full before the
converter does (the sensor is known to be linear up to 0.45 of the range at
unit gain, no further), and whether a channel far past the range disturbs
the others.

`optiscan sweep` (`optiscan/sweep.py`), motor power off, no film needed, after the
holder load: for every set of gain codes (default 0, 0, 0 and 27, 12, 22) the
vendor's front-end calibration with those codes in place of its own, then 128
dark lines and 128 lit lines of open light at every line period (default 100,
125, 150, 175, 200, 250 per cent of the vendor's), read without the shading
table. About half a minute. `python3 tools/sweep.py <directory>` gives per
block the level, the level per unit of line period (1.00 while everything is
linear), the noise of a pixel from line to line, lit and dark, and the
electrons a count stands for. It shows where the sensor or the converter
ends, whether `LPERIOD` holds with motor power off (the time of a block), and
whether the gain codes change the ratio of signal to noise at the same light.
Like `calibrate` it ends with reg 0x01 = 02, 0x02 = 00, 0x03 = 20.

`optiscan frametest` (`optiscan/frametest.py`), on film: the scan frame by frame
with every pass over the same lines (default 1600 lines from line 3338, the
start of the first window) at gain codes 0, 0, 0, one pass per exposure of
`--exposures` (default 2, 2, 4, 4, 6, 6, 12, 12; 1 to 4, 6, 8, 12, 16 are
there), then the quit move. The passes take 7 minutes with the defaults,
moves and returns apart. `python3 tools/frametest.py <directory>` gives for
every pass the share of each channel past the converter's range and the
level against the first pass, and for two passes with the same exposure the
shift between them and the noise in thin, middle and dense places of the
film. It rests on everything "Frame by frame" lists as not known, and on
exposures 12 and 16 (a quarter step every 16.8 and 22.4 ms); 12 ran on the
scanner 2026-12-07, 16 never.

Both are tested against the model of the scanner only
(`tests/test_experiments.py`); the two tools were tried on made-up data with
a known noise, a known full pixel and a pass moved by one line.

### The sweep with the slot empty (2026-12-11)

`optiscan start` with no holder (no move), then `optiscan sweep --no-holder`:
no load; in its place the load's last writes (`36 = fc`, `3a = 00`,
`36 = fc`, `33 = 0e`, no motor), then the sweep as always, the reads of
0x101, 0x31 and 0x32 taking the empty slot's holder bits (no loader bit in
0x101, 0x31 ff, 0x32 bit 2 clear). It ran to its end, 24 blocks, and left
0x01 = 02, 0x02 = 00, 0x03 = 20, 0x31 = ff, 0x32 = 9d, 0x33 = 2e,
0x100 = f0, 0x101 = d8. Blocks in `local/captures/sweep-20261211-noholder`.
Against the sweep with the holder loaded an hour before, same lamp
(`sweep-20261211-matte`): open light at gain code 0 and the vendor's period
1.005, 0.997, 0.986 of it (red, green, blue), pixel by pixel 0.98 to 1.01;
noise and S/N the same. So the light the calibration sees does not depend on
the holder: the sensor and lamp can be measured without one. **[hw]**

`optiscan calibrate --no-holder` after a new `start` with the slot empty ran
to its end as well (2026-12-11 14:34, `local/captures/calibrate-20261211-143446-noholder`),
left 0x01 = 02, 0x02 = 00, 0x31 = ff, 0x32 = 9d, 0x33 = 0e, 0x100 = f0,
0x03 = 20, 0x101 = d8: offsets +3, -1, 0, white 33184, 45271, 51948, gain
codes 44, 33, 27 (the trace of 2026-12-06: 47, 37, 43). Whole white line
27858, 37925, 40358 against 28843, 38287, 32373 in `calibrate-20261207-112252`:
0.966, 0.991, 1.247 with the lamp changed by hand. **[hw]**

(The lamp of these sweeps was changed by hand on 2026-12-11: lamp-board trimmer
R4 turned to its end, white current 25.4 to 31.9 mA, and five blue 3 mm LEDs
on the empty IR footprints D1, D3, D5, D7, D9; the log is in
`local/photos/2026-12-11/lamp-measurements.md`. The blue LEDs were taken off
again the same day: their bodies took about a fifth of the white light and
made the line uneven. With R4 alone, `sweep --no-holder`
(`local/captures/sweep-20261211-noblue`) reads open light at gain code 0 and
the vendor's period 35819, 48048, 41449, 1.231, 1.233, 1.260 times 2026-12-07,
max/min along the line 1.27, 1.25, 1.25 as with the factory setting. **[hw]**)

### The raised lamp current against the factory lamp (2026-12-11)

The same strip scanned frame by frame at exposure 3 (`scan --after-pass
--plan`) with the factory lamp (`local/scans/20261208-eighth-frames`) and
with R4 at its end and no blue LEDs (`local/scans/20261211-152412`); the
frames match at 0.955 (green, 32 x 32 blocks). Both passes shading-corrected
to the same level (frame means 26651, 13057, 7471 and 26179, 12883, 7281). **[hw]**

| | factory lamp | R4 raised | change |
|---|---|---|---|
| open light at gain code 0, vendor period (sweeps) | 29090, 38963, 32905 | 35819, 48048, 41449 | +23, +23, +26 % |
| max/min of the light along the line | 1.26 | 1.25 to 1.27 | none |
| S/N of open light (sweep, gain 0, period 100 %) | 102, 121, 109 | 113, 138, 124 | +11, +14, +14 % |
| gain codes of the frame scan | 7, 0, 0 | 0, 0, 0 | |
| fine texture on film (grain and noise), red, dense to thin | | | x0.89, 0.94, 0.90, 0.82 |
| fine texture on film, green | | | x0.95, 1.06, 1.02, 0.97 |
| fine texture on film, blue | | | x0.85, 0.93, 0.93, 0.89 |
| finest detail band (0.4 to 0.5 cycles a pixel) | | | red x0.88, green x0.93 to 1.00, blue x0.88 |
| longest unclipped exposure per colour (prescan) | 3.5, 5.9, 12 | 2.8, 4.7, 10.5 | 15 to 20 % shorter |
| frame at its exposure per colour | 589 s | 434 s | -26 % |

Fine texture: the standard deviation of a 4-neighbour high-pass in 32 x 32
blocks, the medians of blocks binned by the factory scan's level (lowest
tenth, to the median, to nine tenths, above), frames 1 to 6. Detail band:
the square root of the power ratio along and across the line, frames 2 to 4.
On film this texture is the grain and the scanner's noise together, and one
pass cannot tell them apart: the medians above are lower in red and blue, but
three 500 x 500 spots of frame 6 read 1 to 19 % more texture in the new pass
(high-pass over mean, red 4.47, 5.04, 5.34 % against 4.04, 5.07, 5.19 %), as
a sharper grain would. The scanner's own noise is the sweep's: S/N +11 to
14 %. No spot shows the change to the eye.

The raw frames keep the sensor's colour rows apart: red 12 lines before
green, blue 12 after, the same in both scans; the crops below take that off.

Crops at 100 % (600 x 600 pixels, 3600 dpi) of frames 2 and 1, the vendor's
QuickScan Plus TIFF of 2026-12-08 (`~/Documents/QuickScanPlus_Doc/`, 8 bit)
beside the two OptiScan scans; all three inverted the same plain way (white
of each frame from its 99.7th percentile, 0.5 to 99.5 % stretch, gamma 2.2),
no other processing. The specks are dust on the film, in all three. Both
OptiScan scans have the strip emulsion up (they match without a mirror, and
the scan of 2026-12-08 was emulsion up), the vendor picture emulsion down,
which this scanner does not hold in focus ("The film the other side up"): its
softness against them is mostly the film's side, not the vendor's program.

![Frame 2, roof](images/frame-2-vendor-factory-now.jpg)

![Frame 1, glass door](images/frame-1-vendor-factory-now.jpg)

### The sweep on the scanner (2026-12-07)

`optiscan sweep --gains 0,0,0 --gains 27,12,22 --gains 50,50,50` after `start`
and `load`, empty holder; first run of this sequence on the scanner. It ran
to its end, 36 blocks, and left 0x01 = 02, 0x02 = 00, 0x03 = 20, 0x09 = 00,
0x31 = f7, 0x32 = 9d, 0x33 = 0e, 0x100 = f0, 0x101 = d8. Blocks in
`local/captures/sweep-20261207-182120`, read with `tools/sweep.py`. **[hw]**

Gain codes 0, 0, 0 (offsets 41, 41, 43), red, green, blue:

| Period | Took, s | Level | Per unit | Noise lit | Noise dark | S/N | Cut % |
|---|---|---|---|---|---|---|---|
| 100 % | 0.78 | 29090, 38964, 32906 | 1.00, 1.00, 1.00 | 285.5, 323.0, 302.8 | 28.2, 29.9, 29.8 | 102, 121, 109 | 0, 0, 0 |
| 125 % | 0.96 | 36622, 48706, 41407 | 1.01, 1.00, 1.01 | 316.0, 345.6, 331.9 | 28.2, 29.9, 29.7 | 116, 141, 125 | 0, 0, 0 |
| 150 % | 1.13 | 44076, 57667, 49683 | 1.01, 0.99, 1.01 | 339.4, 316.7, 348.7 | 28.2, 29.9, 29.8 | 130, 182, 142 | 0, 0, 0 |
| 175 % | 1.32 | 51297, 63800, 57449 | 1.01, 0.94, 1.00 | 348.5, 60.9, 333.8 | 28.3, 29.9, 29.8 | 147, -, 172 | 0, 52.1, 0 |
| 200 % | 1.49 | 58037, 64862, 63528 | 1.00, 0.83, 0.97 | 317.7, 0.0, 166.3 | 28.2, 29.9, 29.8 | 183, -, - | 0, 96.7, 48.7 |
| 250 % | 1.86 | 64777, 64880, 64854 | 0.89, 0.67, 0.79 | 0, 0, 0 | 28.3, 29.9, 29.8 | - | 89.5, 100, 100 |

Gain codes 27, 12, 22 (offsets 27, 34, 30): 45282, 46318, 46468 at 100 %
(1.557, 1.189, 1.412 times the levels at code 0), noise lit 443.0, 385.1,
427.2, dark 43.9, 35.4, 42.0, S/N 102, 120, 109; at 125 % S/N 116, 141, 125;
cut off from 150 % on. Gain codes 50, 50, 50 (offsets 12, 13, 15): every lit
block cut off at 65055 to 65265, dark noise 82.9, 87.2, 87.7.

What it says:

- `LPERIOD` sets the line period with motor power off. A block of 128 lines
  takes 0.72 s x period / 100 plus 0.06 s at every period and every gain,
  and the level per unit of period stays at 1.00 to 1.01.
- The gain code does not change the ratio of signal to noise: the same S/N
  at the same period with codes 0, 0, 0 and 27, 12, 22.
- The converter adds no noise of its own that can be seen. Dark noise over
  gain: 28.2, 29.9, 29.8 at gain 1; 28.1, 29.7, 29.8 at 1.56, 1.19, 1.41;
  27.6, 29.1, 29.2 at 3.0. A weak channel gains nothing from a higher code.
- The dark noise does not rise with the line period from 100 to 250 %.
- The mean level is linear up to the converter's end (cut-off at 64800 to
  64900 at code 0, 65055 to 65265 at code 50). The noise of the lit lines
  stops following the square root above about 50000 counts with nothing
  counted as cut off: red 348 at 51297 and 318 at 58037 where 379 and 403
  would follow from the block at 100 %, green 317 at 57667 for 393. Read as
  a pixel running full near 50000 counts at unit gain, a little below the
  converter's end. Not ruled out: part of the line cut off below what the
  tool counts.
- Open light at code 0 and the vendor's period is 0.44, 0.59, 0.50 of the
  range, a little below the 0.48, 0.63, 0.53 worked out above. With a
  ceiling of 50000 counts and the same shares of a colour negative (0.48,
  0.22, 0.12) the film base reaches it at about 3.6, 5.8 and 12.6 times the
  vendor's exposure. Worked out, not measured on film.
- The gain codes are 1.557, 1.189, 1.412 for 27, 12, 22, as computed.

So the range there is comes at unit gain, the noise is bought with exposure
alone, and the longest exposure of a channel is set by about 50000 counts at
code 0. `frametest` need not be repeated with other `--gains`.

### A pass backwards (written 2026-12-07, run once that day)

`optiscan backtest` (`optiscan/backtest.py`), a trial, not a vendor sequence; run once
on the scanner (below).

Known:

- Reverse motion is proven for feed moves only. The second move of the holder
  load has MTRREV (reg 0x02 = 1c) and the chip stops it by itself at the home
  sensor ("Holder moves"). The moves at start and at quit have BACKSCAN (reg
  0x09 = 08) with reg 0x02 = 18, and run outwards. MTRREV is bit 2 of reg 0x02,
  BACKSCAN bit 3 of reg 0x09. The vendor driver uses BACKSCAN
  (`CScan::StartMove`) for positioning moves only.
- A scan-type start with MTRREV has never been sent, by the vendor driver or
  by this driver. The pass has reg 0x02 = 30 (AGOHOME | MTRPWR) and the chip
  brings the holder home by itself after the last line.

The sequence, one calibration (as in "Frame by frame"): pass 0 forward over
`--lines` lines (default 1600) from `--first-line` (default 3338), the chip's
own return; pass 1: the fast move to `first_line + lines`, the same pass with
reg 0x02 = 34 (the pass's 30 plus MTRREV) and nothing else changed, the same
wait for the return, then `quit`. Exposure 2 for both (`--exposure`), gain
codes as the frame-by-frame scan has them. On the model of the scanner
(`tests/test_backtest.py`) the transfers of the two passes differ in the feed
length of the move and in reg 0x02 = 34 for 30 in the pass registers; reg
0x02 is written back to 30 after the pass.

Safety bound, checked before anything is sent: `first_line + 2 x lines` within
the lines of a whole pass at 3600 dpi. If the scanner ignores the direction
bit and runs the pass forward from `first_line + lines`, the holder stays
inside the travel of an ordinary whole pass.

Not known: see the end of "The pass backwards on the scanner". If the holder
is not at the home sensor afterwards the run ends and the owner must switch
the scanner off and on and run `eject`.

`python3 tools/backtest.py <directory>` reads `frame-1.raw` (forward) and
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
frame (item 3 of "Planned"). The second pass would start where the first ended,
which saves the return and the move per frame: 3 to 25 s against a frame's pass
of 93 s.

#### The pass backwards on the scanner (2026-12-07 20:53)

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
- `tools/backtest.py`: the second pass turned round matches the first at a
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
offsets between the channels are measured, see "There and back on the scanner"
(2026-12-07 21:10); so is a backward pass starting where a forward one stopped,
and whether the shift repeats within a run.

#### There and back without the return (written 2026-12-07, run once that day)

Not the vendor's sequence. `optiscan/backtest.py` `sweeps`, run with
`optiscan backtest --sweeps 2,2,2,2` (one exposure per pass, at least two, each
one of the exposures of a pass), `optiscan/framescan.py` keys "stay" and "here".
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

Not known: see the end of "There and back on the scanner".

`--pause SECONDS` (written 2026-12-07 at the author's suggestion that a pause
before reversing might remove the offset; run once, see "There and back with a pause before each reversal"): with
`--sweeps`, each pass that starts where the last one stopped waits that long,
with the motor stopped and nothing written, before its `003=30`; the pause is
recorded as "pause_seconds" in the pass result. The first backward trial
already had a fast move of about a second or more between the passes and
still showed 75 lines.

#### There and back on the scanner (2026-12-07 21:10)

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
- `tools/backtest.py` (shift in lines along the holder, pixels across;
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

What `python3 tools/backtest.py <directory>` is meant to answer, from which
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


#### There and back over a whole frame with two exposures (2026-12-07 21:23)

Command `backtest --sweeps 2,6 --lines 5500`, run once, output
`local/scans/20261207-212350-backtest`. Film in the holder. The first `load` of
that session failed in the known way (reg 0x101 d9, f9, f8 on the forward move;
see "Two loads that failed"); after a power cycle, with `load` started before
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
- `tools/backtest.py`: the backward pass turned round against the forward one:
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


#### There and back with a pause before each reversal (2026-12-07 21:33)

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


### Joining a short and a long exposure (written 2026-12-07)

Since 2026-12-27 the passes are placed by `tools/place.py` first (pull request 45, by sipkewoudstra), and by the blocks described
here only when it finds too little to go by. Tiles of 256 x 256 over the whole width, a row every 64 lines, give for each row the
shift along, the tilt, the shift across and the width; the pass is resampled with Lanczos 3. Measured with an estimator of its own,
what is left of the shift along in rms lines, middle of the frame / its last 328 lines:

| passes | blocks | as sent (a row every 128 lines, none in the last 200) | a row every 64 lines, to the end |
|---|---|---|---|
| 135i, frame 3, forward against backward | 1.40 / 1.35 | 0.49 / 2.80 | 0.28 / 0.28 |
| 135, two scans of one strip, frame 1 | 1.19 / 0.33 | 0.58 / 3.06 | 0.36 / 0.25 |
| frame 2 | 1.01 / 0.53 | 0.60 / 1.89 | 0.37 / 0.29 |
| frame 3 | 1.19 / 1.02 | 0.67 / 1.07 | 0.39 / 0.39 |
| frame 4 | 1.50 / 0.50 | 0.71 / 0.85 | 0.44 / 0.34 |
| frame 5 | 1.28 / 1.43 | 0.76 / 2.46 | 0.48 / 0.19 |
| frame 6 | 1.41 / 1.64 | 0.73 / 2.84 | 0.40 / 1.43 |

The shift swings by a line or two within some 400 lines and goes on doing so to the last line. No scan has been made with it yet.
Two strips are left where it is about as far off as the blocks, both to be looked at again with the single passes of one scan of a 135:

- The last 100 lines or so of a pass that ends with the film: past the middle of the last row of tiles the shift is held. On the 135
  rows above, cut where the film ends, 0.4 to 1.7 lines rms over the last 230 lines (blocks 0.5 to 4.0); the table has 17 to 98 lines of bar
  behind the film there. A last row of tiles of 128 x 128 brought it to 0.4 to 0.9.
- The start when the first pass of the frame ran backwards: the picture then begins before the first row (`SKIP`). On the 135i pair
  with the roles changed 1.15 lines rms over some 180 lines (blocks 1.39); with `SKIP` 128 it was 0.35. Two scans of a strip cannot judge that,
  their bar lies some 70 lines elsewhere against the film, and there it pulled the start off by 8 to 49 lines.

Neither way compares the placed pass with the reference: a pass whose motor slips by more than some 120 lines would be averaged in
off its place, as before. A check by cells of 32 x 32 was tried and left out: on a 135 it threw away 64-line bands that lay right, as
one or two cells decided for the whole width. scan.json says of each pass whether it was placed "fine", by the "blocks", or "dropped".
The rest of this section is of 2026-12-07.

`python3 tools/merge.py <backtest dir> [--out DIR] [--short N --long N]`
joins two stored passes of one stretch, one with a short and one with a long
line exposure, into `merged.raw` (format of `frame-1.raw`, on the short pass's
lines) and `merged.json`. Nothing here talks to the scanner. Method: the
backward pass is turned round; a shift map from green in blocks of 200 lines
(the search of `tools/backtest.py`, the line shift refined by a parabola
through the correlation, bad blocks filled from good neighbours, median of
three, linear in between; the pixel shift rounded); the long pass resampled
onto the short one's lines; per channel long = a * short + b fitted on 8 x 8
block means (the scale is measured, not assumed); weight of the long pass 1
below 0.85 and 0 above 0.95 of the level at which the long pass clips, by the
largest long value within 2 lines and 2 pixels; merged = w * (long - b) / a +
(1 - w) * short. **Checked only on one pair of passes**
(`local/scans/20261207-212350-backtest`, 5500 lines, exposures 2 and 6; 8 s)
and, for the alignment only, on the equal-exposure pair 1 and 2 of
`20261207-213349-backtest` with `--force` (a 0.9992-1.0017, b +1, as it
should be).

Numbers of the real run:

- Shift: 26 of 27 blocks match (the first block, corr 0.11, does not); lines
  -92.9 to -82.5, pixels -2 to 0; 89 lines of the short pass have no long data.
- The levels of the two passes are about the same, not 3 times apart: a
  1.035 (red), 1.039 (green), 1.045 (blue), b -17, -9, -13 counts, spread of
  the block means 10, 7, 9 counts. (The calibration is made at each exposure,
  so the exposure number does not scale the raw values.)
- **The design assumed the long pass clips near full scale; it does not.** At
  exposure 6 the red of the long pass piles up at about 33500-34000 (a
  plateau of most pixels, median 33135, maximum 37568) while the short red
  goes up to 52435; green (maximum 23763) and blue (13697) of the long pass do
  not clip. The tool therefore finds the clip level per channel from the
  blocks (red 36212 by its measure) and puts the weights against that.
- Shares taken from long / mixed / short: red 59.9 / 9.7 / 30.5 %, green and
  blue 99.9 / 0 / 0.1 % (the 0.1 % are the lines without long data).
- Long (in the short scale) minus short where both are unclipped, by quartile
  of the short level: medians within +-30 counts (red +-40) in every band,
  spread (one pixel, noise of both passes) 30-45 counts in the darkest bands
  and 110-600 in the brighter ones.
- Noise (pixel-to-pixel difference over sqrt 2, in the darkest tenth of the
  blocks where the long pass is used, 32 x 32 pixels): short against merged
  red 353 -> 293 (x0.83, at level 13330), green 354 -> 338 (x0.95, level
  8642), blue 202 -> 167 (x0.82, level 4678). Less than the root of the light
  (x0.58); the equal-exposure pair gives x0.88-0.92 by the same measure, so
  part of that figure is the grain of the film, which both passes see, not
  noise.
  The measured split between scanner noise and film grain is in
  "Scanner noise against film grain from two repeated passes" below.


### Exposure per colour by passes there and back (written 2026-12-07, run once that day on one frame)

The aim: every colour of every frame with as much light as it can take. The
chip's own exposure per colour reaches only 1.5 times between the channels
("Exposure per colour"), so the light is given by whole passes instead. Not the
vendor's sequence. Everything at 3600 dpi in quarter steps: more lines along
(7200) add no detail, and there is no pass at sensor speed 1.

1. `optiscan prescan` (or `optiscan meter <pass.raw> --out <dir>`): per frame the
   longest exposure of each colour, `meter.channel_exposures`: the longest n of
   1, 2, 3, 4, 6, 8, 12 with (thinnest place of the picture as a share of open
   light) x n x (open light at gain code 0: 28900, 38700, 32600 counts) <= 0.9
   x 50000 counts, where a pixel runs full ("The sweep on the scanner"). Worked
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
3. `python3 tools/merge.py <dir> [--sheet] [--passes 1,2,3]`: per frame the
   reference is the pass with the shortest exposure; every other pass is turned
   round if backward, aligned, scaled and given its weight as in "Joining a
   short and a long exposure"; merged = sum(w x E x y) / sum(w x E) with the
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

#### One frame on the scanner (2026-12-07 22:06)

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
- Join (`tools/merge.py --sheet`): pass 2 turned round lies 80.0 to 93.2 lines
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

#### What the join keeps of the grain (2026-12-07)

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

#### There and back in the editor (written 2026-12-12, not run on the scanner)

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
- The join is `tools/merge.py` as before: a backward pass is turned round and laid on the first by blocks. What is
  lost of the finest detail is in the table above.
- The live strip shows a backward pass from the far end of the frame down, its lines placed without the shift of
  82 to 93 lines.

#### `scan --plan --ultra`: two forward passes per frame (written 2026-12-07, run once that day, see below)

At the author's wish: a mode against the scanner's noise in blue that keeps the
grain. Per frame two plain forward passes, each with its fast move and the
chip's return (`frame_sweeps(..., forward=True)`, as the frame test ran
passes): the first at the shortest of the frame's exposures per colour (the
ordinary pass), the second at blue's (`pass.channel_exposures` of the prescan,
or `--channel-exposures R,G,B`; `--frames` picks frames). `tools/merge.py`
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

#### Ultra on the scanner: 3 + 12 and twice 3 (2026-12-07, each run once)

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

#### Against the vendor's pass of the same film (read 2026-12-07)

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

### Scanner noise against film grain from two repeated passes (2026-12-07)

Data: passes 2 and 4 of `local/scans/20261207-211026-backtest` (both
backward, exposure 2, same 1600 lines, shift between them 0 lines and 0
pixels). Lines 200-1480, centre 2048 pixels, blocks of 32x32. Per block and
channel: noise in one pass = std of the pixel-to-pixel difference across /
sqrt 2; scanner noise = std of the pixel-to-pixel difference of (pass 2 -
pass 4) / 2 (grain and picture are the same in both and cancel); film part =
root of the difference of the squares. Medians over blocks by quartile of
level. Computed by a one-off script, not a tool in the repo.

| channel | level | noise in one pass | scanner | film part | scanner share of variance | level / scanner noise |
|---|---|---|---|---|---|---|
| red | 17137 | 382.7 | 288.2 | 251.9 | 57 % | 59 |
| red | 27640 | 684.1 | 371.4 | 574.4 | 29 % | 74 |
| red | 37230 | 718.1 | 437.0 | 569.8 | 37 % | 85 |
| red | 46438 | 728.8 | 510.2 | 520.4 | 49 % | 91 |
| green | 8798 | 321.5 | 191.5 | 258.2 | 36 % | 46 |
| green | 14097 | 462.1 | 237.2 | 396.5 | 26 % | 59 |
| green | 17904 | 427.0 | 265.8 | 334.2 | 39 % | 67 |
| green | 20668 | 468.6 | 312.3 | 349.3 | 44 % | 66 |
| blue | 4844 | 211.2 | 152.8 | 145.8 | 52 % | 32 |
| blue | 8700 | 272.2 | 195.3 | 189.6 | 51 % | 45 |
| blue | 10613 | 247.4 | 214.6 | 123.1 | 75 % | 49 |
| blue | 11674 | 282.7 | 230.7 | 163.5 | 67 % | 51 |

- The plain std of the pass difference (not pixel-differenced) is 5-25 %
  higher (red 322.5 at 17137, blue 177.8 at 4844): some of the difference
  between passes is not white.
- Scanner noise is uncorrelated between channels: correlation of the pass
  difference red-green -0.001, green-blue 0.001, red-blue 0.003. Film detail
  (pixel difference of the mean of the two passes) correlates between
  channels 0.59 (red-green at a line offset of -12, blue-green at +12, the
  known offsets between the channel rows). So the colour speckle of a scan is
  scanner noise; grain is mostly common to the channels.
- Scanner noise grows about as the root of the level (red 288 at 17137 to 510
  at 46438: x1.77 for a level x2.71, root 1.65): it is noise of the light, in
  agreement with the sweep (the converter adds none). Blue is worst: least
  light through the orange mask.
- Agreement with the join: scanner part divided by root 3 (exposure 6 against
  2), film part kept, predicts x0.81 blue, x0.79 red, x0.87 green in dense
  film; the join measured x0.82, x0.83, x0.95.
- Consequence: only more light per channel lowers the colour noise: longer
  exposure for green and blue (red clips at exposure 6, green at 12, blue
  nowhere in the frame test), i.e. exposure per colour in the pass or a join
  with a longer second exposure.
- Limits: one pair of passes, one stretch of one frame; "film part" also
  holds fine picture texture.

### The frame test on the scanner (2026-12-07 19:15)

`optiscan frametest` with the defaults after `start` and `load`, a colour
negative in the holder; `local/scans/20261207-191509-frametest`, read with
`tools/frametest.py`. The first run of the frame-by-frame sequence on the
scanner. **[hw]**

- The sequence ran to its end and the quit move followed (0.918 s, vendor
  0.92). Every move to the lines took 1.6 s, the holder was back 2.4 to
  3.2 s after the last data. The passes of 1600 lines took 17.9, 35.9, 53.8
  and 107.6 s at exposures 2, 4, 6 and 12. After the passes: 0x02 = 30,
  0x03 = 20, 0x101 = f8; after the quit: 0x01 = 22, 0x02 = 18, 0x31 = 77,
  0x32 = 9f, 0x33 = 8e, 0x101 = f8.
- Dark lines at the line period of each exposure, against exposure 1 (red,
  green, blue): +2.2, +2.2, +1.8 counts at 2; +6.0, +6.2, +4.9 at 4; +9.9,
  +9.9, +8.0 at 6; +21.5, +21.3, +17.1 at 12. Their scans took 1.50, 2.96,
  4.42 and 8.82 s, 3 to 5 % over the time the line period alone gives.
- Gain codes 0, 0, 0, offsets 40, 42, 41, white lines 28802, 38357, 32357.
  Levels of the first pass: thin places 45417, 20106, 11405, dense 17761,
  9107, 4973.

| exposure | cut off, % (r g b) | level against pass 1 (r g b) | shift of the pair, lines | alike moved / unmoved | noise of the dense places, % (r g b) |
|---|---|---|---|---|---|
| 2 | 0, 0, 0 | 1.000, 0.999, 1.001 (pass 2) | 3 | 0.916 / 0.887 | 3.79, 6.39, 7.45 |
| 4 | 0, 0, 0 | 1.02, 1.03, 1.02 | 1 | 0.997 / 0.996 | 1.39, 1.99, 2.56 |
| 6 | 3.2, 0, 0 | 0.96, 1.04, 1.04 | -1 | 0.998 / 0.993 | 1.02, 1.39, 1.91 |
| 12 | 20.5, 10.1, 0 | 0.60, 0.87, 1.07 | 3 | 0.995 / 0.945 | cut, 1.37, 1.77 |

What it says:

- Red is cut at exposure 6 already, green at 12, blue nowhere. The sweep had
  them reach the ceiling at about 3.6, 5.8 and 12.6; on this film it is
  between 4 and 6, between 6 and 12, and past 12.
- From 4 to 6 the noise falls about as the square root of the light. From 6
  to 12 blue falls from 1.91 to 1.77 where the light alone would give 1.35,
  and green does not fall: past about 6 the grain of the film is what is
  seen. The tool names 4 for red and 6 for green and blue as the shortest
  exposure within 10 % of the lowest noise.
- The pair at exposure 2 is not to be trusted: its passes are 3 lines apart
  and alike only to 0.916 where the other pairs have 0.995 to 0.998, so its
  noise is likely raised by the two passes not matching, and the fall from 2
  to 4 by more than the square root is not a finding.
- Two passes over the same lines are 3, 1, -1 and 3 lines apart along and 0
  pixels across. Joining passes needs the shift along found for every pair;
  the move does not repeat to the line.
- The level rises with the exposure by more than the exposure: +2 % at 4,
  +4 % at 6 (green, blue), +7 % for blue at 12. The lamp warming over the 7
  minutes and a sensor not linear on film would both do it; the trial does
  not tell them apart. (The next section: it is not the pixels running full.)

#### Where the sensor stops being linear, from the frame test (read 2026-12-07)

`python3 tools/response.py local/scans/20261207-191509-frametest`: the passes
at 4, 6 and 12 against the two at 2, by the counts above the dark level the
sensor had collected in the longer pass (value x exposure x white line /
table level; gain codes 0, 0, 0). Medians over means of 8 x 8 pixels. Columns
in thousands of counts, from:

| | 8 | 12 | 16 | 20 | 24 | 28 | 32 | 36 | 40 | 44 | 48 | 52 | 56 | 60 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| red at 4 | | 1.022 | 1.025 | 1.027 | 1.027 | 1.027 | 1.027 | 1.026 | 1.021 | 1.018 | 1.011 | 1.005 | | |
| red at 6 | | | | | 1.042 | 1.043 | 1.040 | 1.038 | 1.036 | 1.032 | 1.025 | 1.018 | 1.002 | 0.967 |
| green at 4 | 1.018 | 1.021 | 1.025 | 1.028 | 1.030 | 1.030 | | | | | | | | |
| green at 6 | | 1.030 | 1.037 | 1.039 | 1.041 | 1.042 | 1.042 | 1.041 | 1.037 | 1.032 | | | | |
| green at 12 | | | | | | | 1.064 | 1.064 | 1.061 | 1.053 | 1.045 | 1.035 | 1.019 | 0.979 |
| blue at 4 | 1.021 | 1.027 | | | | | | | | | | | | |
| blue at 6 | 1.032 | 1.038 | 1.045 | 1.048 | | | | | | | | | | |
| blue at 12 | | 1.060 | 1.063 | 1.065 | 1.070 | 1.074 | 1.075 | 1.075 | 1.072 | | | | | |

(Red at 12 is cut off over a fifth of the lines and left out.)

What it says:

- The ratio is level, within 0.3 %, from about 20000 up to 36000 to 40000
  counts, in every channel and at every exposure. Above that it falls: 0.5 %
  down at 40000 to 44000, 1 to 1.5 % at 44000 to 48000, 2 to 3 % at 52000,
  4 % and more from 56000, where single pixels are cut off. So a pixel is
  linear up to about 40000 counts above the dark level at unit gain, 0.8 of
  the 50000 the sweep found it full at and 0.6 of the converter's range, and
  bends over smoothly from there. The mean of open light in the sweep stayed
  linear to the converter's end; why the two differ is not known (means of
  8 x 8 pixels of film against means of whole lines of open light).
- The noise of the pairs says the same: in counts it rises with the level up
  to 40000 to 48000 and falls above (red at 4: 501 at 40000 to 44000, 405 at
  48000 to 52000).
- This is why the join had to stay below half of the clip level ("`scan
  --plan --ultra`" above), and what "a channel reads low well before it
  clips" is.
- The rise of the level with the exposure (+2.7, +4.2, +7.5 % at 4, 6, 12)
  is there at every level, so it is not the pixels running full. It is a
  little smaller at the low end (green at 4: 1.018 at 8000 counts, 1.030 at
  24000), as a black level off by some tens of counts in one of the passes
  would make it. The cause is not found.

The longest exposure that keeps the film base of a channel within 40000
counts, with the base at 0.476, 0.212, 0.115 of open light (13800, 8200, 3750
counts per unit of exposure): 2.9 for red, 4.9 for green, 10.7 for blue. Of
the exposures there are: 3 for red (the base at about 41000, at the very edge:
the clearest film reads no more than 0.5 % low), 4 for green, 8 for blue (at
12 the base is at about 45000, 1 % low). Worked out from the one trial; a pass
of the whole frame has not been read this way.

What follows for several passes of a frame:

- The ordinary pass at 3 is where red allows; 4 would put the red base at
  55000.
- A second pass has a physical reason only for a channel short of light. The
  mask of the film leaves blue 3.7 times and green 1.7 times less light than
  red, the exposure of a pass is one for all channels, and red sets it. A
  second forward pass at blue's exposure fills blue; red gets nothing from
  it. Two equal passes can give at most x0.71 of the scanner's noise and gave
  x0.82 to x0.94 in luminance ("Ultra on the scanner" above), the rest being
  grain, which both passes share. No pass adds sharpness or range.
- By this curve the long pass of the pair would better be at 8 than at 12:
  blue still linear, green usable over more of the frame, a third less time.
  Not run on the scanner.

### Sharpness from a blade (written 2026-12-07, run once that day)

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
lies inside a window. Then `python3 tools/edge.py <directory>/pass.raw`: the
slanted edge of ISO 12233, per direction and channel the rise of the step,
the MTF, the light that reaches under the blade near the edge and the level
far under it (no light at all: the black level of a pass), and the MTF50
window by window and for both halves of the line (focus over the holder).
Checked on a drawn pass only: blurs of 1.2 and 1.5 pixels come back as MTF50
0.158 and 0.126 for 0.156 and 0.125. The blade must not stand above the
holder or be able to slide: the holder is drawn in by the motor.

#### The blade on the scanner (2026-12-07 20:13)

A double-edged razor blade in the film channel under window 1, its long
edges 10 to 15 degrees off the direction of the holder, its lower end past
the bar into window 2; nothing held it but the holder. `scan --open-light
--exposure 1` after `start` and `load`: 36219 lines, the pass 202.8 s, the
holder back after 15.4 s, gain codes 27, 12, 22, then the quit move, 0.919 s.
`local/scans/20261207-201306`; `tools/edge.py` on its `pass.raw`. **[hw]**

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
  in red. Reading the sensor's second row ("Sensor speed 1 on the scanner")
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

### The film the other side up (2026-12-07 23:18)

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

### Dust without infrared (written 2026-12-07)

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

`python3 tools/dust.py <pass.raw>` writes both kinds as a mask per frame
(255 sure, 128 likely, the size of frame-N.tif) and a sheet of the places to
check by eye. It repairs nothing. Scratches scatter light and stay bright:
not found.

### Lamp brightness (read 2026-12-07)

From `CAsic::LampOn`, `CAsic::LampLowPowerSel`, `CGL126::XPASEL`,
`CGL126::MTLLAMP`, `CGL126::LEDCNT` and the symbol list. **[mac]**, **[cfg]**

- The driver switches the lamp with one bit, `LAMPPWR` (reg 0x03 bit 4);
  `XPASEL` (bit 5) picks the source. `LampOn` writes nothing else.
- It has one more setting, `LampLowPowerSel`: config `LampWarm` names a
  register and a mask, set for low power and cleared for full (`DarkShading`
  clears it). This model's config has no `LampWarm`, so nothing is ever
  dimmed: the lamp runs at what the board gives.
- No register for the lamp's current or duty cycle among the chip's
  accessors: `FASTPWM` and `MTRPWM` belong to the motor, `MTLLAMP` (reg 0x05
  bits 4, 5) and `LAMPTIM` to the lamp's time-out. `LEDCNT` is the low four
  bits of reg 0x5f (07 in the scan set-up); what it drives on this board has
  not been read.

So more light per pixel comes from the line period alone.

### Sensor settings the vendor does not use (read 2026-12-07; speed 1 tried once that day)

`ScanInfoVID_07B3_PID_1422.plist` **[cfg]** and the driver **[mac]**. Of
this only the `Speed1` register set has been sent to the scanner, once, in a
calibration ("Sensor speed 1 on the scanner" below).

- `HWDPI` 7200 and a register set `Speed1` (`SENSORSPEED` 1) beside the
  `Speed2` (`SENSORSPEED` 2) that every mode of this model includes. The two
  differ in regs 0x18 (10 for 00), 0x5a/0x5b (2a6a for 6222), 0x52 to 0x57
  (the same six values in another order), 0x70 to 0x73 (0a0b0b0c for
  00010102) and bit 7 of 0x32 (clear for set). `AreaPage` is 10368 units wide
  at 7200 per inch, twice the 5184 pixels of a line. With `StaggeredLine` -4
  this reads like a sensor of two rows of 3600 per inch set half a pixel
  apart, 7200 per inch across when both are read. Whether this scanner's
  sensor is one is not known.
- `SoftwareAverage` 1, `MULTITG` 0, `MultiExposure` 1 (see "Longer exposure").
- The driver has the code for such a sensor. `CAsic::SensorDpi` is `HWDPI`
  (7200); the resolution across is that divided by the sensor speed.
  `CScan::SetScanBuf`: when the resolution asked equals the sensor's, the odd
  and the even pixels of a line are taken from lines `StaggeredLine` apart (4
  at 7200 per inch, the sign from the parity of STRPIXEL - TGW - 2 x TGSHLD),
  and `GetStaggeredColorLine` puts a line together from six rows, two per
  colour. With this model's config that branch is never reached: every mode
  includes `Speed2`, and `PhysicalDpi` is 3600.
- What a line at speed 1 would be, by `CScan::MaximizeGain` (the white line of
  the calibration): STRPIXEL = TGW + 2 x TGSHLD + dummy = 35 as now (regs 0x21
  to 0x24 are the same in both sets), pixels = `AreaPage` 10368 x 7200 /
  (sensor speed x `UnitDPI` 7200) = 10368, so ENDPIXEL 10403, DPISET 1200 as
  now; 62208 bytes. `CAsic::SetMAXWD` (regs 0x28 to 0x2a): pixels / 2 + 10871,
  which gives the recorded 0x2b77 for 512 pixels and 0x3497 for 5184, and
  0x3eb7 for 10368 (10871 = 2718 x 4 - 1, 2718 being the step of the addresses
  in regs 0xe0 to 0xf7; those look like memory regions, not sensor clocks, and
  are the same for the short and the whole line). Reg 0x2b for one such line:
  08. The line period stays 14000 ticks of 400 ns; `CAsic::PixelTime` gives
  300 ns a pixel, so 10438 pixels take 3.1 ms of the 5.6.

`calibrate --sensor-speed 1` (`optiscan/calibrate.py`, `session.SPEED1`) is the
trial for this: the front-end calibration with the `Speed1` values in the
register table and the white line read with 10368 pixels; motor power off as
in every calibration scan, the short black scans unchanged. Reg 0x32 then
reads 1f after the table instead of 9f: bit 7 is an output the two sets
differ in, and what it switches on this board is not known.
`tools/sensorline.py` says of the stored line whether neighbouring pixels are
each their own or repeat in pairs. If they are their own, a pass needs the
shading table at twice the length (where the chip keeps it has not been read)
and the two rows brought together 4 lines apart.

#### Sensor speed 1 on the scanner (2026-12-07 19:30)

`calibrate --sensor-speed 1` after `start` and `load`, holder in, open light;
lines in `local/captures/calibrate-20261207-193038-speed1`. Registers after:
0x01 = 02, 0x02 = 00, 0x03 = 20, 0x31 = f7, 0x32 = 1d (9d at speed 2: bit 7
clear, as written), 0x33 = 2e, 0x35 = fb, 0x100 = f0, 0x101 = d8; reg 0x101
went through the same values as in a calibration at speed 2. Nothing was sent
after it: neither `scan` nor `quit` has been run from 0x32 = 1d. **[hw]**

- The white line came whole, 62208 bytes, 10368 pixels. Mean 30950, 41033,
  34818 as the command counts it, against 31138, 41583, 34786 at speed 2 an
  hour before; gain codes 47, 37, 43 against 46, 37, 43. A pixel at speed 1
  gets the light of a pixel at speed 2, not half of it.
- Covered pixels at the start: 60 against 31, and the two after them at half
  level where speed 2 has one. The same width read twice as often.
- Neighbours do not repeat. With the slow change along the line taken out,
  pixels differ by 1.07, 0.89, 1.22 % rms (speed 2: 1.07, 0.88, 0.97); the
  mean difference inside a pair (pixels 2k, 2k + 1) over that across pairs is
  1.02, 0.98, 1.00.
- The line of speed 2 is the odd pixels. The unevenness of a speed 2 white
  line follows that of the odd pixels of this line, one pixel on (speed 2
  pixel k against pixel 2k - 1), with a correlation of 0.21, 0.14, 0.13,
  which is what two speed 2 lines of different runs give against each other
  (0.21, 0.14, 0.12; the rest is noise of single lines). Against the even
  pixels it is 0 (below 0.03 at that shift, below 0.07 at any within 6
  pixels). So the even pixels are lit pixels of their own that the vendor's
  mode never reads.
- Blue: the even pixels read 1.5 % above the odd ones; red and green are
  level (0.999, 0.998).
- Black at unit gain is 190 to 230 counts higher than at speed 2 (2689, 2721,
  2679 at offset 0x80 against 2498, 2492, 2455), so the offsets came out -7,
  -12, -8 for 7, 8, 10. Not looked into.

What this does not show: that the even pixels sit half a pixel between the
odd ones. Over open light there is no picture to tell by; it takes a pass, or
at least lines over an edge, read at speed 1. It is what a sensor of two rows
of 3600 per inch would give, and what the driver's unused staggered-line code
is for. `tools/sensorline.py` takes the file `white-line.bin`, not the
directory.

Along the holder: `scan --dpi 7200` (`session.PASS_DPIS`). The motor's quarter
steps are 1/14400 inch, so two a line give 7200 lines per inch with the
arithmetic of "Other resolutions": step period 14000 x 7200 / (3600 << 2) =
7000 ticks, the scan table of the pass with twice the exposure in quarter
steps, which has been run; the line period stays the vendor's 14000, STEPNO 2,
reg 0x2b 08, LINCNT 72437 (72000 + 48 + 1 + 388), 2.25 GB, twice the time of
the vendor's pass. The sensor rows lie 48 and 24 lines apart. A line is as
wide and as long exposed as at 3600 and the holder moves half as far during
it; `optiscan/frames.py` averages two lines to a pixel, which gives the light of
the pass with twice the exposure without any place running out sooner. Quarter
steps only. Not the vendor's (`PhysicalDpi` 3600).

#### A pass at sensor speed 1 on the scanner (2026-12-08 10:30)

`speedtest` (`optiscan/speedtest.py`) after `start` and `load`, film in the
holder: the calibration of `calibrate --sensor-speed 1`, then lines 3338 to
4937 of the whole pass twice, first at sensor speed 1 (10368 pixels a line,
62208 bytes), then, with the `Speed2` values written back (regs 0x18, 0x52 to
0x57, 0x5a, 0x5b, 0x70 to 0x73, bit 7 of reg 0x32), at speed 2. Both passes
without the chip's shading table: reg 0x01 = 02 in the registers of the pass
and the start with 03, as the calibration scans, for 22 and 23; the window
and MAXWD of the wide white line (0x86/0x87 = 28a3, 0x29/0x2a = 3eb7), reg
0x2b for lines of 62208 bytes. No dark or white lines, no table upload. Not
the vendor's. Data in `local/scans/20261208-speedtest`. **[hw]**

- Both passes came whole: 1600 lines each in 9.0 s, the move to the lines
  1.6 s, the holder back 2.3 s after the last data, the same for both. The
  chip and the USB keep up with twice the data of a pass. Gain codes 3, 0, 0
  (the half-scale target of the passes frame by frame), offsets 38, 41, 43.
- After the run: 0x01 = 22, 0x02 = 30, 0x03 = 20, 0x32 = 9d, 0x100 = f0,
  0x101 = f8, what a pass leaves; `quit` ran from it (move 0.915 s). Reg 0x32
  read 1d before the `Speed2` values went back, as on 2026-12-07.
- The even pixels are a row of their own, read two lines apart from the odd
  ones. The high pass along the sensor of the even pixels against the mean of
  their two odd neighbours correlates best with the even pixels taken two
  lines earlier: 0.80, 0.74, 0.63 (red, green, blue) against 0.36, 0.27, 0.23
  on the same line and 0.18, 0.13, 0.10 two lines later. Two lines of a pass
  at 3600 are the config's `StaggeredLine` 4 at 7200.
- Across, the even pixels sit half way between the odd ones: against the odd
  picture resampled at k + s the correlation is highest at s = 0.5 (0.77,
  0.71, 0.59; 0.59, 0.53, 0.44 at s = 0 and at s = 1). A row that only
  repeated the mean of its neighbours would give the same s; the row
  distance above is what says these are other pixels. So the sensor has two
  rows of 3600 per inch half a pixel apart: 7200 per inch across.
- Level: even over odd 1.000, 0.998, 1.025. Blue again reads higher on the
  even pixels (1.5 % on the white line of 2026-12-07).
- What it adds on film: the power along the sensor above 1800 cycles per
  inch (3600 dpi), against the power of the difference of adjacent lines (an
  upper bound of the noise), is 1.22, 1.16, 1.11 times in 1800 to 2250 and
  1.07, 1.05, 1.03 and less above. The picture ends at about 4500 dpi, as the
  blade said ("The blade on the scanner"): the lens, not the sensor.
- Below 1800 cycles per inch the picture of 10368 pixels has twice the power
  of the odd pixels alone, which read the same as the pass at speed 2 (within
  1 %): twice the pixels in the same time. Summed in pairs they should give
  the noise of twice the exposure without a longer pass; the noise of the
  pairs has not been measured.

Not done: a shading table for this mode (the unevenness of the columns is
1.2 to 1.3 % rms and was taken out from the pass itself), a whole pass, the
colours brought to the same line in the pictures `tools/speedtest.py` writes
(they show colour fringes), and any measure of noise. One run on one stretch
of one frame.

#### Noise of pixel pairs at sensor speed 1 (from the trial above)

The same two passes, a scratch script of the day: blocks of 16 x 16 pixels of
3600, the flattest fifth of them chosen on the pass at speed 2, lines 260 to
1560; a pair is an odd pixel and the even pixel beside it taken two lines
earlier, averaged. Noise of the pairs over the noise of the pass at speed 2,
in dense, middle and thin film: red 0.91, 0.94, 0.91; green 0.92, 0.93, 0.91;
blue 0.89, 0.91, 0.86. The odd pixels alone equal the pass at speed 2 within
1 %. Twice the light would give 0.71 if the noise were the scanner's alone;
in flat film most of it is grain, which both rows see (the noise there is
about 4.5 % of the level). One stretch of one frame.

#### A whole pass at sensor speed 1 (written 2026-12-08)

`scan --sensor-speed 1` (`optiscan/widescan.py`, `WideScan`) and, frame by
frame, `scan --plan <prescan> --sensor-speed 1` (`WideFramePasses`). Not the
vendor's; `tests/test_widescan.py` runs both on the model of the scanner. The
whole pass and the scan frame by frame each ran on the scanner once (below).

- The set-up and the front-end calibration are those of
  `calibrate --sensor-speed 1`; the pass is that of the trial above: scan
  mode 03, reg 0x86/0x87 = 28 a3, reg 0x29/0x2a = 3e b7, reg 0x2b by
  `CAsic::SetBUFSEL` for lines of 62208 bytes. After the holder is back the
  registers of speed 2 are written again and reg 0x32 gets its bit 7, as the
  trial did between its passes.
- The chip's shading table is 5184 entries long, and where a table of twice
  the length would go is not known, so none is uploaded. In its place, the
  holder at the home sensor and motor power off: 64 dark lines at the
  vendor's line period, 64 more at every longer line period of the run, the
  lamp on again, 64 lines of open light. They are read as the dark lines of a
  longer exposure are (`Scan._still_lines`) with the line of speed 1 and
  reg 0x27 = 40: 64 lines of 62208 bytes are the 3981312 bytes of the
  vendor's 128 lines, one read. The offsets stay those of the dark lines.
  New on the scanner: these still scans at speed 1, a pass at speed 1 of
  more than 1600 lines or at a longer line period, `quit` right after the
  registers of speed 2.
- The driver writes what the sensor gave to `sensor.raw` (frame by frame:
  `frame-N-sensor.raw`) with `sensor.json`. `optiscan/picture/wide.py` then
  writes `pass.raw` (`frame-N.raw`) with lines of 10368 pixels and a `.json`
  beside it that says so: every sample less its dark level at the line
  period of the pass, times the level asked for open light over the open
  light it gave less its dark level, the gain limited to 0xffff / 0x4000 as
  an entry of the chip's table is (`optiscan/shading.py`); and the pixels with
  an even number taken from two lines earlier (four at 7200 lines per inch).
  `python3 tools/wide.py <directory>` does it again from the stored files.
  On the pass of the trial the correlation of the fine detail of even and
  odd neighbours goes from 0.49 to 0.82 by it. The flat field itself has
  only been run on made-up still lines: the trial took none.
- Only 3600 and 7200 lines per inch along the holder (the rows are a whole
  number of lines apart at these), only with levels that keep open light
  below full scale, frame by frame only forward passes with the chip's
  return.
- Frames, pictures, the editor and `tools/cut.py` take lines of either width
  (`frames.pass_width`). A picture has square pixels at the lower of the two
  resolutions: a pass at 3600 lines per inch gives pictures of 3600 with
  pairs of pixels averaged, a pass at 7200 pictures of 7200 with nothing
  averaged. A frame cut from the trial's pass at speed 1 this way correlates
  0.98 to 0.99 with the same frame of its pass at speed 2.
- A cancelled pass at speed 1 (the Eject button of the page or the scanner)
  ends as at speed 2, the chip bringing the holder home, and then writes the
  registers of speed 2 back as the end of a whole pass does, so that the
  eject can follow (it reads reg 0x32 = 9d). Written 2026-12-11; not run on
  the scanner.
- The stripe correction of the pictures smooths over a number of pixels, so
  on a pass at 7200 across it reaches half as far over the film. Not
  adjusted.

#### The whole pass at sensor speed 1 on the scanner (2026-12-08)

`scan --sensor-speed 1` after `load`, film in the holder, everything else the
command's defaults (3600 lines per inch, exposure 2, quarter steps, our
levels): `local/scans/20261208-wide`. First try. **[hw]**

- 36219 lines of 36219, the pass 405.6 s (the 405.6 s of a pass at speed 2
  with exposure 2), the holder back 15.5 s after the last data, the quit move
  right after the registers of speed 2 0.915 s, the holder at the slot.
  After the pass 0x01 = 22, 0x02 = 30, 0x32 = 9d, 0x101 = f8, as after any
  pass. Gain codes 27, 11, 21, offsets 24, 34, 30.
- The still scans of 64 lines at speed 1: dark 0.42 s, dark at exposure 2
  0.79 s, open light 0.42 s (64 lines are 0.36 and 0.72 s). Dark 540, 650,
  659 counts (LINEDARK asks for 768), at exposure 2 +2.8, +2.3, +2.0. Open
  light 46100, 46400, 46600, nowhere above 49700, so not cut off; over its
  64 lines it drifts by less than 0.1 %. Open light less dark, even pixels
  over odd: 0.999, 0.998, 1.015; from column to column it varies by 0.5,
  0.4, 0.8 % rms, which is what the flat field takes out.
- `sensor.raw` and `pass.raw` 2.25 GB each. In film (frame 1, lines 5000 to
  7000) the fine detail of even and odd neighbours correlates 0.49, 0.53,
  0.38 as the sensor gives it and 0.89, 0.86, 0.80 in `pass.raw`; the level
  of even over odd pixels goes from 1.000, 0.997, 1.019 to 1.000, 0.999,
  1.004. Nothing at 65535. The bars of the holder read 181, 65, 48.
- Six frames found, 5093 to 5115 x 3480 to 3491 pixels of 3600 (pairs
  averaged); positives made, looked at as the preview sheet only: no stripes
  or steps to be seen at that size.
- Noise in frame 1, pairs against the odd pixels alone (what the vendor's
  mode reads), flattest fifth of 16 x 16 blocks, dense, middle and thin
  film: red 0.95, 0.95, 0.95; green 0.94, 0.95, 0.93; blue 0.93, 0.92, 0.91.

#### Frame by frame at sensor speed 1 on the scanner (2026-12-08)

`prescan` (speed 2 as always, 17.0 s, six frames, exposure 3 for all), then
`scan --after-pass --plan <prescan> --sensor-speed 1`:
`local/scans/20261208-wide-frames`. First try, the same film as the whole
pass above. **[hw]**

- Gain codes 7, 0, 0 (white aimed at half of full scale: 32900, 39600,
  33900, the highest column 42100), offsets 34, 38, 41. Still scans: dark
  0.41 s, dark at exposure 3 1.16 s (+4.1, +3.4, +3.2 counts), open light
  0.41 s.
- Six passes of 5513 to 5537 lines at exposure 3, 92.6 to 93.1 s each, the
  move to the frame 1.6 to 12.8 s, the holder back 4.1 to 15.3 s after the
  last data, then the registers of speed 2 and the quit move, 0.915 s.
- Nothing at 65535 in the frames looked at (1 and 4); even and odd
  neighbours correlate 0.52 to 0.74 as the sensor gives them and 0.84 to
  0.93 after `optiscan/picture/wide.py`, the level of even over odd pixels
  1.000, 0.999, 1.004. The pictures were not looked at.

#### Both rows by default: the normal scan and ultra resolution (2026-12-11)

From 2026-12-11 the normal scan reads both rows of the sensor (sensor speed 1)
and averages each pair of neighbouring pixels (2i, 2i+1) into one, after the
flat field and the two-line shift of `optiscan/picture/wide.py` (`develop(...,
average=True)`): `pass.raw` of 5184 pixels a line as before, `pass.json` with
`"averaged": true`, `sensor.raw` (or `frame-N-sensor.raw`) removed. "Ultra
resolution" keeps the 10368 pixels. One row (speed 2) is left only where speed
1 cannot run: the 300 dpi preview and `prescan` (the rows are not a whole
number of lines apart there), passes below 3600 dpi, `--vendor-levels` and
`--open-light`. `WideFramePasses` takes the forward chains of
`framescan.chain_sweeps` ("stay", "here") and the exposures of OptiScan.
Decided by the owner; written and run the same day. **[hw]**

On the scanner, 2026-12-11 evening, through the editor, the same strip:

- Frames 1 and 2, normal, exposure 1, one forward chain: 72 s in all with the
  calibration; frame 1 move 1.2 s, pass 30.5 s, stopped without the return
  (0x101 = d0); frame 2 from there, 30.5 s, the holder back 4.9 s after the last
  data. The frames averaged to 5184 pixels and laid into one pass.raw; no sensor
  files left. The first chain at speed 1 and the first exposure 1 at speed 1.
- Noise of frame 1 (`optiscan/picture/noise.py`, blocks of 32), the averaged
  pass against the same frame at speed 2 and exposure 1 scanned an hour before:
  whole frame red 0.92, green 0.81, blue 0.84; dense film 0.90, 0.88, 0.91;
  signal to noise 39 to 42, 33 to 41, 26 to 31. Levels within 0.5 %.
- Frame 3, ultra resolution, exposure 2.8 (the preview's advice; dark lines at
  2.8 taken once): move 4.8 s, pass 86.8 s, return 6.8 s; pass.raw of 10368
  pixels, the window across doubled. The first try was not joined:
  `tools/merge.py` took `frame-1-sensor.raw` (kept in ultra) for a second pass;
  fixed. The second try joined, but no pass.json was written beside the joined
  pass.raw, so the editor read it as 72438 lines of 5184; `app/scanner.py`
  `join_frames` and `join_preview` now write it.
- Frame 4, normal, the page's Eject 3.5 s after the job began: the pass was
  under way (8 lines of 62208 bytes in `frame-1-sensor.raw`); cancelled, the chip
  brought the holder home, the registers of speed 2 written back
  (`Wide._cancelled_home`), the quit move; "Cancelled. Holder out." The first
  cancelled pass at speed 1.

Ctrl-C of the command line, the same evening: `prescan` (speed 2, 300 dpi)
interrupted at 30 % of its pass (8.9 s). One line ("interrupted: the scanner may
still be moving; ..."), exit code 130, nothing written after it. The scanner
read 0x01 = 23, 0x32 = 99, 0x101 = 85 (motor bit and lamp set, the holder away
from home), the owner heard the motor stopped: the chip stops the pass when
nobody reads its buffer. Off, on, `eject` four times (each the inch-out move,
0x101 read d0 at the start each time) brought the holder out; the fourth read
gpio = 01 before it and 08 became 44 on the interrupt endpoint (the scanner's
button?).

Half resolution (the editor's Sensor choice, written 2026-12-11, not run on
the scanner): the normal pass at 3600 dpi, then each pair of lines averaged
(`wide.halve`, floats before the rounding) into a pass of 1800 dpi (18110
lines, the last one black); the export of a pass at 1800 dpi averages the pixel
pairs across too, so a pixel of the picture has the light of eight sensor
pixels. Frames are joined at 3600 dpi as normal and halved before they are laid
into the pass; they add up on the last half resolution scan of the film only.

On the scanner the same evening: frames 1 and 2 in half resolution, exposure 1,
one chain (move 1.2 s, passes 30.5 s each, return 4.9 s; 72 s with the
calibration and the join), pass.raw of 18110 lines. Against the normal chain
of an hour before made 2x2 in software, frame 1 has the same noise (blocks of
32: red 1.01, green 0.98, blue 1.00): half resolution is the normal scan made
smaller, no more light reaches a given area of film. Measured at each scan's
own pixels the blocks of half resolution read more (red 1.24, green 1.13, blue
0.99), a block of 32 covering four times the film and so more of its texture.

After this the editor's Resolution and Sensor became one choice (the owner,
2026-12-11): Ultra 7200 dpi (speed 1, both rows kept, 7200 along), 3600 dpi
(both rows averaged), 1800 dpi (half resolution), for the strip and the frames
alike. The fast passes of one row at 1200 and 1800 dpi
left the page (`scan --dpi` keeps them). An ultra pass at 3600 along gave
nothing in a picture: frames.picture_steps averages the pixel pairs across to
square pixels of 3600 dpi, the same as the normal scan.

Frame by frame at 7200 (written and run 2026-12-11): `framescan.chain_sweeps`
takes the frames' lines at 7200 and sends each fast move to a whole line of
3600 (a pass after a move begins at an even line); `FramePasses` and
`WideFramePasses` take dpi 7200 with eighth steps, as the whole pass; the join
of OptiScan (`tools/merge.py`) reads lines of 10368. On the scanner, through
the editor: frames 1 and 2 at exposure 1 in one chain, frame 2 with OptiScan
(4.9 and 10.9). Passes 61.1 s, 61.0 s (the chain: stop with 0x101 = d0, the
next from there, return 4.9 s), 299.2 s and 665.5 s (each after a move of
3.0 s, return 5.2 and 5.7 s); about 20 minutes in all. The first eighth-step
passes at 7200 on the scanner. The three passes of frame 2 joined: noise of
the dense film 0.43, 0.42, 0.37 of the first pass alone (red, green, blue).
pass.raw of 72437 lines of 10368 pixels; the frames open on the cut table at
10224 x 6986. The four frame-N-sensor.raw (678 MB each) are kept, as for every
ultra pass. On the first open of a fresh pass of 4.5 GB in the simulation the
page lost requests while the server built its caches, and its tabs did not
answer until the page was loaded again; on the scanner it opened.

The whole strip at 7200, sensor speed 1, eighth steps, exposure 1, from the
editor the same evening (`local/scans/20261211-215410`): the pass about 6.5
minutes (data from 21:54:28 to 22:01:01), the holder home, the rows joined in
30 s; pass.raw and sensor.raw of 72437 lines of 10368 pixels (4.5 GB each),
row distance 4 lines. All six frames found (windows of 10190 to 10211 lines)
and opened on the cut table (frame 1: 10198 x 6985). The first whole pass at
7200 in eighth steps and the first at sensor speed 1 at 7200.

#### A quieter motor on the scanner (2026-12-08)

The owner finds the hum of the pass the main nuisance of the scanner. Two
things were tried: a finer step and less motor current. **[hw]**

- Registers: reg 0xa0 bits 0-2 are the step select of the pass (STEPSEL),
  bits 3-5 that of fast moves (FSTPSEL); 1 is a half step (the vendor's only
  value), 2 a quarter, 3 an eighth. Reg 0x3b bits 6-7 are VRSCAN, bits 2-3
  VRMOVE (the motor reference voltage for the pass and for fast moves); the
  vendor writes 3 in both (reg 0x3b = ff).
- Short moves with `steptest` (`optiscan/steptest.py`: 6.35 mm forward at the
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
  known. VRSCAN (`scan --motor-current N`) was never run in a pass; the owner
  dropped the current as a lever.
- A whole pass in eighth steps (reg 0xa0 = 0b),
  `scan --sensor-speed 1 --eighth-steps`, exposure 2, ran once, first try:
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
  "Two loads that failed". The registers read after one of them were the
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
  `scan --quarter-steps` gives the former default for the whole pass,
  `--half-steps` the vendor's. Not run in eighth steps: any pass frame by
  frame (`scan --plan`), a pass at 7200 lines per inch, passes backwards, a
  pass at sensor speed 2. The fast moves (start, load, quit, the move to a
  frame, the chip's return) are still the vendor's half steps.

#### The long way home in eighth steps on a 135i (2026-12-25)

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

#### Faster idle moves: the trial (written and run 2026-12-10)

Every fast move runs the vendor's curve at `MotorBackRatio = 80` %: 2400 full steps a second, 17 mm/s. In a scan
frame by frame the moves to the frames and the returns take about 1.5 of 12 minutes, with three passes a frame
more than 4. `movetest --speed PERCENT` (`optiscan/movetest.py`), after `load` with the lamp off: the first load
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

**A whole step (2026-12-10, at the owner's wish, for more torque).** `steptest full`: step select 0 of the fast moves
(reg 0xa0 = 01), never written by the vendor: 900 steps (390 in the feed length) at 5.6 ms, the same 6.35 mm in the
same time as the other step sizes. Run once after `load`, right after a run in half steps: forward 5.081 s (half:
5.082), the home sensor back after 0.330 s (half: 0.351 s; the way back at 100 % of the curve in eighth steps). So
the chip takes 0 as a whole step and the holder goes about as far (6 % less time back; one run each, not looked
into). To the owner's ear the motor crunches badly in whole steps. Not used for any move; a fast move in whole steps
(at the top of the curve) has not been run. **[hw]**

#### Every move in eighth steps (2026-12-08)

At the owner's wish every fast holder move is in eighth steps too
(`optiscan/moves.py`; `--half-step-moves` before a command gives the vendor's):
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
  with the lamp on, the passes backwards, `steptest`.

#### The modes against each other and against the vendor program (2026-12-08)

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
    with our own passes ("The film the other side up": 0.54, 0.23, 0.09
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
  (`tools/stripes.py`).
- Sensor speed 1 against the default pass, frame 1, noise and grain together
  in the quietest fifth of blocks: x 0.87-0.90 in the three colours.
- Ultra (3 and 12): blue x 0.82-0.94, red and green x 1.00; 9 of 27 blocks
  matched in the join. Six more minutes a frame for that: not worth a pass of
  its own.

#### The pass at 7200 lines per inch on the scanner (2026-12-07 19:46)

`scan --dpi 7200` after `load`, film in the holder, everything else at its
default, so exposure 2 and not the 1 of the arithmetic above: a line every
11.2 ms. `local/scans/20261207-194603`. **[hw]**

- 72437 lines of 72437, the pass 811.2 s (72437 x 11.2 ms = 811.3), the
  holder back 15.5 s after the last data as after a pass at 3600. After:
  0x01 = 22, 0x02 = 30, 0x03 = 20, 0x32 = 9d, 0x33 = 0e, 0x101 = f8. The quit
  move followed, 0.915 s. Gain codes 27, 12, 21, offsets 27, 36, 31; dark
  lines at exposure 2 +3.7, +2.6, +2.5 counts, their scan 1.49 s.
- Six frames cut, 5074 to 5122 by 3486 to 3495 pixels after two lines are
  averaged to one; frame 1 is lines 7070 to 17315 of the pass.
- No detail beyond 3600 lines per inch (the film lay emulsion down, out of
  focus; emulsion up there is some, see the next section). Spectrum of frame 1 (lines 8000 to
  16191, pixels 1500 to 3999, Hann windows of 1024), amplitude in counts by
  band, along the holder: above 0.25 cycles a line, the limit of a pass at
  3600, it is level at 394, 235, 198 (red, green, blue), which is the floor
  of the pass at 3600 of the same film at the same exposure
  (`20261207-182902`: 396, 235, 197). The picture is down to within 6 % of
  that floor by 0.2 cycles a line (green 249 for 235), that is 0.4 cycles a
  pixel of 3600: the place where it was lost in the passes at 3600 ("Sharpness
  from a blade"). The frames themselves were not looked at.
- So along the holder the lens and the height of a pixel set the limit, not
  the motor's step. What the pass gives is two lines to a pixel: the light of
  twice the exposure in the same time as a pass at 3600 with twice the
  exposure.

#### The pass at 7200 with the film the other side up (2026-12-08 00:09)

The pass above was of film that lay emulsion down, which this scanner does
not have in focus ("The film the other side up"). The same pass with the
emulsion up: `scan --dpi 7200 --exposure 2 --mirror` after `load`,
`local/scans/20261208-flip-7200`. **[hw]**

- 72437 lines of 72437, the pass 811.2 s, the holder back 15.5 s after the
  last data, the quit move 0.915 s. Gain codes 28, 12, 22, offsets 25, 35,
  31; dark lines at exposure 2 +3.2, +2.6, +2.6 counts. Six frames, frame 1
  lines 7082 to 17294.
- Spectrum along the holder as above (frame 1, lines 8000 to 16191, Hann
  windows of 1024, every fifth pixel of 1375 to 3874, the mirror of 1500 to
  3999), amplitude in counts, red, green, blue; the floor is 394, 235, 198:

  | cycles a line | lines per inch | emulsion down (`194603`) | emulsion up |
  |---|---|---|---|
  | 0.15 to 0.20 | 2160 to 2880 | 419, 273, 204 | 1174, 433, 404 |
  | 0.20 to 0.25 | 2880 to 3600 | 409, 249, 200 | 634, 303, 281 |
  | 0.25 to 0.30 | 3600 to 4320 | 402, 240, 199 | 421, 250, 222 |
  | 0.30 to 0.35 | 4320 to 5040 | 394, 236, 198 | 395, 236, 203 |
  | above 0.35 | above 5040 | 394, 235, 198 | 395, 235, 199 |

- So with the film in focus there is detail beyond 3600 lines per inch along
  the holder, but little: 6 to 12 % above the floor in amplitude between
  3600 and 4320, nothing above. The pass does not double the resolution.
- Just below the limit of 3600 the pass keeps more than a pass at 3600 of
  the same side at the same exposure (`20261207-231837`: 514 and 445, 268
  and 253, 236 and 222 in its two top bands, 0.40 to 0.50 cycles a line,
  floor 399, 236, 198): in red about 3.4 times the power above the floor. A
  line of a pass at 3600 is smeared by the holder's travel over a whole
  line, a line at 7200 over half of one.
- The pictures do not keep this: they average two lines to one pixel.
  Keeping it would take pictures with 7200 lines along.
- Not checked: that frame 1 is the same frame of the film in both passes at
  7200 (the comparison is of grain, not of a place); the frames themselves
  were not looked at.

### The 135i in the vendor driver of 2025 (read 2026-12-07)

From the installer `OpticFilm135i_V2.8.8.2_12L` (QuickScan Plus 2.8.8.2,
`ScanApi` built 2025-11-18, x86_64 and arm64; the driver read everywhere else
in this file is the one of QuickScan Plus 2.5.3.2, built 2020-06-05) and the
help guide of the 135i, version 1.3. Unpacked and read, not installed, not
run. **[cfg]** **[mac]**

- The settings of the 135 (`ScanInfoVID_07B3_PID_1422.plist`) are the same in
  both drivers but for `StandbyOffTime` (10, now 15). The new driver brings
  nothing for the 135.
- The driver's own change list (`Resources/Modify`) names no change to
  calibration, exposure or the pass of the film scanners: stand-by, the
  holder loader of the 135i, new models.
- The settings of the 135i (`PID_1436`) did change between the two drivers,
  and they are for the same chip, the same line of 10400 pixels and the same
  `Speed1` and `Speed2` tables as the 135:
  - `LINEGAIN` 0xd600 in every mode (it was 0x10000; the 135 has 0x14000):
    the white line of the front-end calibration is aimed at 0.84 of full
    scale, not above it. Our own levels aim at 0.75 for the reason given in
    "What the vendor's levels leave uncorrected". `PIXELGAIN` 0x14000,
    0x14800, 0x15600 without infrared, 0xf000 with it; `LINEDARK` 0x300 and
    `PIXELDARK` 0x200 as on the 135.
  - The last number of `AREASHADING` is 0 (the 135 has 1).
  - Reg 0x90 = 00 2a f8 in every mode: `EXPB` = 11000, with reg 0x17 left at
    0c (`TGMODE` 0) and nothing written to `EXPR` and `EXPG`. What `EXPB`
    does with `TGMODE` 0 is not known; by the arithmetic of "Exposure per
    colour" it would leave blue 3000 of the 14000 ticks, which fits no
    reading of the film's colours, so the register most likely serves the infrared lamp
    there: its on-time within the line, if the lamp hangs on the chip's
    output for the blue exposure. The driver's code does not say so: it
    switches infrared by bit 5 of reg 0x32 (`IRMASK` 0x32, 0x20; the modes
    with infrared set it, the others clear it) and never touches `EXPB`
    for it; the value comes from the settings file alone, in the modes
    without infrared too. The 135 has no such lamp.
  - A new key `ShutterReg` = 0x15, 0x10 (the driver of 2020 has no such
    key), and every mode sets bit 4 of reg 0x15. `CScan::StopScan` clears
    that bit after the stop register. What the bit switches is not known.
  - `Speed2` starts the front end with gain codes 1c, 1c, 1c and offsets 80
    (the 135: all 0) and sets bit 3 of reg 0x33.
  - Reg 0x3b, 0x3c per resolution: 00 01 at 1200, 3600 and 7200, 02 00 at
    600 (the 135: ff, and bits 6-7 of 0x3c cleared).
  - `Motor/Curve` 30, 2500, 180 (the 135: 30, 3000, 180), `MotorBackRatio`
    50 (80), `SDramRefreshTime` 0x0d.
- The 135i scans 7200 per inch across with the `Speed1` table: its modes
  include `Speed1` at 7200, and that table differs from the one in the 135's
  file by `SYSTEMCLOCK` alone (60, the 135's file says 40) and one absent
  write (reg 0x19). So the register set of `calibrate --sensor-speed 1` is
  one the vendor does use, on the 135i. The guide gives the 135 a hardware
  resolution of 3600 and the 135i 7200: whether the sensor of the 135 has
  the second row of pixels is still not known.
- The guide: the 135i takes about 360 s for a strip at 3600 with infrared
  and 25 minutes at 7200, the 135 about 205 s at 3600; 7200 is offered on
  64-bit Windows only. Nothing in it about exposure or calibration.

Nothing here is a setting to copy to the 135 untried. Bit 4 of reg 0x15 could
be tried on it by reading alone, a single white line with motor power off, as
`calibrate --channel-exposure` is; it is not written. Reg 0x90 with `TGMODE`
0 is not worth a trial if it is the infrared lamp's.

### The infrared bit of the 135i on the 135 (trial of 2026-12-08)

Asked by the author: the 135 turned out to have the second row of pixels the
vendor never reads, so does it have the infrared lamp too? The driver of the
135i switches infrared in `CScan::Calibration` with two things only: the lamp
off (`CAsic::_LAMPPWR`) and bit 5 of reg 0x32 set (`IRMASK` 0x32, 0x20, 0x20).

Two trials on the 135, after the holder load, motor power off throughout
(scripts of the day, not in the repository; the blocks are in
`local/captures/irline-20261208` and `irline2-20261208`): the front-end
calibration as always (gain codes 27, 11, 21, white 31100, 41700, 35100), the
lamp off, then blocks of 128 lines read as the dark lines are
(`Scan._still_lines`), reg 0x32 put back to 9d after the blocks with the bit.

| block | red | green | blue |
|---|---|---|---|
| dark | 566.8 | 676.4 | 696.5 |
| reg 0x32 = bd | 566.7 | 676.4 | 696.6 |
| dark again | 566.9 | 676.6 | 696.8 |
| second run: dark | 569.8 | 678.3 | 698.5 |
| reg 0x32 = bd, reg 0x90-0x92 = 00 2a f8 (the 135i's `EXPB`, `TGMODE` 0) | 570.0 | 678.4 | 698.7 |
| reg 0x32 = bd, reg 0x8a-0x92 = 00 2a f8 three times | 570.3 | 679.0 | 698.7 |
| dark again | 569.9 | 679.1 | 698.7 |

The noise of a line is 35 to 44 counts, the blocks differ by less than a
count, in every eighth of the line as well, and that much the dark level
drifts between two dark blocks. Reg 0x101 read d8 with the bit set, as
without it. Before that the bit was set once from the state after `start`
(reg 0x32 9f to bf and back), nothing else changing.

So what switches the infrared lamp of the 135i lights nothing the sensor of
the 135 sees: no lamp, or none on that output of the chip. Which of the two
cannot be told from the outside.

### How the 135i scans infrared (read 2026-12-12)

Read in the 135i's `ScanApi` of QuickScan Plus 2.8.8.2 (x86_64 slice, decompiled into `local/ghidra-135i`, project
`of135i`) and its settings file. Nothing was run and nothing sent to a scanner; there is no 135i to try it on. By the
author's decision of 2026-12-12 the infrared mode is for the 135i only: on the 135 it is not offered. **[mac]** **[cfg]**

- Two infrared modes, named in the settings as the film mode plus "IR" or "Toggle" (`CRegistry::ReadSettings`):
  - `NegativeIR`, `PositiveIR`: a pass of its own, three channels in a line as always, with the white lamp off and the
    infrared light on.
  - `NegativeToggle`, `PositiveToggle`: one pass in which whole lines alternate between the two lights; the driver
    hands the two pictures to the program (`apiReadDuplex`). `SetUserWindow` takes this mode when the program asks
    for both pictures and `EnableLightIRToggleScan` is 1, as it is in the file. Which line of a pair is the infrared
    one was not read; the order of `PIXELGAIN` (0xf000 three times, then 0x16000 three times) suggests the first.
- What the settings change against `Negative`: reg 0x32 bit 5 set in both; `PIXELGAIN` 0xf000 for infrared; in Toggle
  also reg 0x0c low nibble 1 (`CCDLMT`), reg 0x19 bit 3 (`CNT0_EN`) and regs 0x23-0x24 = 00 01 (`TGW`; the speed
  tables have 00 0f). The same in all three: reg 0x03 bit 4, reg 0x15 bit 4, reg 0x90 = 00 2a f8, `LINEGAIN` 0xd600,
  the speed tables and `LPERIOD`.
- The infrared pass: `SetScanParam` writes the mode's registers, then `CAsic::_LAMPPWR(false)` clears reg 0x03 bit 4,
  then reg 0x32 is read and written with bit 5 set. Its dark lines (`DarkShading`) are read with bit 5 cleared and
  the lamp still off, and the bit is set again after them. Nothing puts the lamp or the bit back after the pass: the
  registers of the next mode do.
- Toggle: the dark lines (`DuplexDarkShading`) are read with the lamp off, `CNT0_EN` off and bit 5 clear, after 100 ms;
  then all three are switched on again. `StartMove` doubles the step count and `StartScan1` the line count, so the
  pass takes about twice the time (the guide: 360 s for a strip with infrared). `CScanApi::StopScan` clears bit 5 and
  `CNT0_EN`; `CScan::StopScan` writes the stop register and then clears reg 0x15 bit 4.
- Calibration: `CScanApi::StartScan` calibrates a film source twice when the settings have `IRMASK`, the second time
  for infrared, with its own offset and gain search and its own dark and white tables under the infrared light
  (`LINEGAIN` 0xd600, `PIXELGAIN` 0xf000). Toggle has one gain and offset of the front end for both lines and a
  dark and a white table for each.
- All three channels of the converter carry infrared; the driver picks none and adds nothing up, and makes no map of
  defects: that is the program's work.
- The infrared picture has another magnification: every line of an infrared pass is resized across with factors
  read from the scanner's flash (`ReadIRScalingInfo`). Our driver never sends the flash requests, so these factors
  would have to be found from the pictures.
- No check of the model in the infrared code: everything hangs on keys of the settings file that the 135's file does
  not have. Reg 0x32 bit 5 is the only switch; no GPIO is used.

Not known: what `CNT0_EN` and reg 0x15 bit 4 do in the chip; what `EXPB` = 11000 is for; why Toggle sets `TGW` to 1;
the scaling factors. The author's way to the scale (2026-12-12): the first calibration holes of the holder are in
both pictures, so the infrared picture is laid on the visible one by them, across and along, before the frames
are compared; it is done since by the edges of the holder's window ("An infrared pass of its own"), and so is the pass. The
picture side is prepared for a file `infrared.raw` beside `pass.raw` (`optiscan/picture/infrared.py`, `tools/irdust.py`:
the infrared pass laid on the visible one, a mask of the defects and their places), tried on made-up data only.

### A recording sent again (written 2026-12-13, removed 2026-12-22)

Removed with the owner's kit `tools/collect135i` once the 135i had sequences of its own and the Scanner Tester
(`tools/tester/`); the code is in git history. What it did:

`optiscan/replay.py` sends a scanner what a `tools/usbtrace` recording of the vendor's program sent it and writes
what comes back into a log of the same format. It is the way to try the 135i from this driver before any sequence
for it exists: the kit for a 135i's owner (`tools/collect135i`) records the vendor's program through a cold start,
a scan at 1200 with infrared and the eject, and then has the replay send that recording to the same scanner, so
what goes out is what the vendor's program sent to that very unit minutes before. Tried on a stand-in scanner
only (`tests/test_replay.py`, the vendor's strip at 3600 from the 135 among the cases); not run on a scanner.

- Sent again, in order: register writes (wValue 0x83, 0x183), bulk set-ups (0x82), table uploads, the ends of
  buffer access and of a read (0x8c, 0x8d), register and GPIO reads, the reads of image data.
- Left out: the flash requests (wValue 0x8b, and 0x8a with an index other than the GPIO's), the interrupt
  endpoint, standard requests (the vendor clears the halts of its pipes when it closes).
- Time: each transfer follows the one before after the recorded gap (30 s at most). Reads of image data are made
  at once, the scanner paces them, as it did for the vendor.
- Before the first write every read that opens the recording has to come back as recorded; if not, the person
  is asked to put the holder as it was or to switch the scanner off and on, and nothing is written meanwhile.
- Reg 0x101 is the only reply acted on. Within a run of reads, a poll that returns what a later poll of the run
  recorded skips to that poll (the scanner is ahead); the last poll before a write waits, 40 s at most, for the
  recorded value (10 minutes when the holder bit differs: the person is told to put the holder in or take it
  out). If the value does not come and differs in bit 0 (motor), bit 3 (holder) or bit 5 (home), the replay
  stops and writes nothing more; other bits and all other registers are only counted.
- What a replay cannot show: whether the vendor's adaptive steps (the gain search of the calibration) would have
  taken another path on this run; the values are those of the recorded run.
- The model check of `optiscan/usbio.py` was not used by the replay. Every other command refused a 135i then.

### The first recordings of a 135i (read 2026-12-17)

From an owner, made with the scanner tester 0.2 (issue 3): QuickScan Plus 2.8.8.1 on an Intel Mac, USB version 0702, one
strip of six frames. Five recordings, no USB error, the image data complete: the program opened and closed, 3600, "with
infrared" at 3600, 1200, the buttons. The logs are in `recordings/135i-schabert68`, the image data is not in the repository. Compared with
the vendor's strip at 3600 on the 135 (`usb-20261207-005531-full-strip-3600`). **[trace]**

- **There is no infrared in them.** Reg 0x32 bit 5 is never set in any recording. The pass called infrared has the
  registers of the plain one (only one gain code of the front end is one step off), the same 36219 lines in the same time
  and a visible-light picture. Whether the option was off in the program, or this version makes no infrared pass with it,
  the recording does not say. So nothing above about infrared is confirmed or refuted.
- The order of the work is that of the 135: wake, the two moves of the load, the gain and offset search on lines of 512
  and 5184 pixels, 128 dark lines (reg 0x03 = 20) and 128 white ones, the pass with reg 0x01 = 23 and 0x02 = 30, the move
  out. The load is made of the same two moves (FEEDL 6690, then 71490) and reg 0x101 goes through the same values.
- Registers of the pass at 3600 that differ, 135 -> 135i: 0x0b 4c -> 8c, 0x15 80 -> 90, 0x32 9d -> 95, 0x3b-0x3c ff 3f ->
  00 01, 0x87 63 -> ab, 0x90-0x92 00 00 00 -> 00 2a f8, 0xe1-0xf5 (addresses of the line buffers, for the longer line).
  0x15, 0x3b-0x3c and 0x90-0x92 are what the settings file says (the section of 2025). 0x2a-0x2b, 0x5e and 0xa5, 0xab
  differ too; 0x5e is the calibration's own result.
- A line is 5256 pixels (the 135: 5184), from the same first pixel: 72 more at the far end. At 1200 it is 1752 pixels and
  12073 lines. The gain and offset search still reads 5184. At 3600 as at 1200 the sensor runs with the `Speed2` table.
- The pass at 3600 takes 135 s, on the 135 203 s: 1.5 times faster with the same 36219 lines and the same `LPERIOD` of
  14000 ticks (regs 0x7d-0x7f). The clock explains it: reg 0x0b = 8c for 4c, `SYSTEMCLOCK` 60 for 40. So a line of the
  135i is exposed for 3.7 ms, of the 135 for 5.6 ms. The pass at 1200 takes 45 s.
- The front end starts from offsets 80 and gain codes 1c, as the settings say, and ended at gain codes 2b, 1f, 23 (the
  135 of the author: 2f, 25, 2b).
- The buttons send the bytes of the 135: 44 eject, 20, 40 and 04 the three film buttons, 08 a holder put in.

Not recorded: infrared, 7200, the panorama holder. They are in the recordings of the next section.

### Recordings of a 135i with VueScan (read 2026-12-18)

From a second owner (issue 5), made with the scanner tester 0.4.1 and 0.4.3: VueScan 9.8.60 on Windows, recorded with
USBPcap, USB version 0702. 33 recordings in two sittings, no USB error. The first sitting (21:15-22:46) left infrared on
by mistake for its later steps; the second (23:03-23:25) is clean and is the one read here unless a recording is named.
The logs are in `recordings/135i-alfonscarpio`, the image data is not in the repository. Read by agents and each claim checked again
by another; the infrared lines also by hand. **[trace]**

**Infrared** (`usb-20261217-230855-infrared` against `-230706-plain`, both 3600, one frame):

- **Infrared is read in the same pass as colour: whole lines alternate**, the infrared line first in each pair. This is
  the vendor's Toggle mode of "How the 135i scans infrared". There is no pass of its own; the preview at 600 is in the
  same mode. The white lamp stays on (reg 0x03 = 30) and no GPIO is written.
- The holder moves at half the speed: the scan table is cut at 14000 ticks against 7000, STEPNO/FASTNO (0xa5, 0xab) 03
  against 06, `LPERIOD` 14000 in both. A pair of lines is one line of 3600; 10626 lines (5126 plain), 39.6 s (19.3 s).
- Registers of the pass that differ from the plain one: 0x0c 00 -> 01 (`CCDLMT`), 0x19 00 -> 08 (`CNT0_EN`), 0x32 95 ->
  bd (bit 5), 0xd1 0a -> 1a; the rest follows from the doubled lines and the window (LINCNT, MAXWD 0x29-0x2a, 0x2b,
  0x5e, the buffer addresses 0xe1-0xf7). The same in both: 0x03, 0x15 = 90, 0x23-0x24 = 00 0f, 0x90-0x92 = 00 2a f8,
  0x0b = 8c. So `TGW` stays 00 0f, not 00 01 as the vendor's file says for Toggle.
- Bit 5 of reg 0x32: VueScan writes bf shortly before every infrared pass, but in the first sitting passes started with
  0x32 = 8d or 95 (written back from a read) still gave infrared lines (`-212946`). 0x0c and 0x19 are always set
  together. Which of the three switches the light is not settled. After the pass VueScan writes 0x19 = 00 and 0x15 = 80.
- Calibration: one gain and offset search, aimed at the colour lines; 256 dark lines (lamp off, 0x19 = 00, 0x32 = 9d)
  and 256 white ones, 128 pairs each; two shading tables of 63192 bytes (5266 entries of 12 bytes) uploaded to two
  addresses (plain: one of 41640). No second calibration with its own gain search, as `CScanApi::StartScan` has for
  `IRMASK`: that is the separate infrared pass, which VueScan never used.
- The data: 16 bits, three channels, 5184 pixels (the whole line; plain is cropped to the frame, 3416). 10560 lines
  arrived of the 10626 asked (plain: all); why not is not known. The infrared line reads about 52700 in all three
  channels over the film whatever the picture (its correlation with the colour picture 0.18), 1300-2600 over the
  holder, with dips at dust; the chip's shading makes the three channels equal. Across, the infrared picture lies on
  the colour one within 0.05 %: no scaling of the kind `ReadIRScalingInfo` suggests is needed at least here.
- The colour lines of the infrared pass are about 1.13 times brighter than the plain pass at the same place; the
  cause is not known.

**Resolutions** (all with clock 0x0b = 8c, `LPERIOD` 14000, reg 0xa0 = 09; bytes = pixels x 6 x lines):

| Pass | DPISET | Pixels (from STRPIXEL) | Table cut-off | Sensor |
|---|---|---|---|---|
| preview 600 | 200 | 640 | 1166 | `Speed2`, 0x32 = 8d |
| 1200 | 400 | 1138 | 2333 | `Speed2`, 95 |
| 1800 | 600 | 1714 | 3500 | `Speed2`, 95 |
| 2400 | 1200 (3600 across) | 3428 | 4666 | `Speed2`, 95 |
| 3600 | 1200 | 3416 | 7000 | `Speed2`, 95 |
| 7200 | 1200 | 6830 | 14000 | `Speed1`, 15 |

- **7200 is the 135's sensor speed 1**: 0x32 bit 7 clear and 0x18, 0x52-0x57, 0x5a-0x5b, 0x70-0x73 exactly as
  `session.SPEED1`, twice the pixels across (a whole line 10512 = 2 x 5256), the two rows 4 lines of 7200 apart
  (computed from the picture), and the motor at half speed with `LPERIOD` unchanged. Our 135 does 7200 with one row
  and `LPERIOD` doubled. The whole-holder 7200 of the first sitting (`-215647-top`) also set 0x1d = 01 and ran 7.47 ms
  a line; what 0x1d does is not known. That recording lost 628 MB of image data in the capture (1245 reads logged
  with their 256-byte tail only), so USBPcap can drop data at this rate.
- VueScan's 2400 reads 3600 across and 2400 along; its scans are cropped to the frame across and along; its whole
  holder passes leave out the vendor's discarded lines (36025 lines at 3600 against QuickScan's 36219).

**Start, holder, panorama, buttons:**

- The load (6690 forward, 71490 back with MTRREV), the eject (3090 with BACKSCAN), the 0x101 trails and the button
  bytes (20, 40, 04, 44, 08) are those of QuickScan on the 135 and the first 135i. Buttons also show as cleared bits
  of reg 0x31 (idle f7).
- The start writes the register table once, without the pauses of the Mac driver, also into a chip already set up
  (PWRBIT set); no motor bit showed after it (what the motor sounded like is not known). It reads the flash and, after
  every image pass, writes a two-byte counter in it with wValue 0x8b (one bit cleared a pass, the next word when a
  word is used up). Our driver still never sends 0x8b.
- Before each pass VueScan calibrates at home, makes one forward move (table 55285..751, about 4990 half steps a
  second) and runs the pass with reg 0x02 = 30 and FEEDL 1, so the chip takes the holder home. It never moves back to
  a frame. A cancel ends the pass as a normal end does (0x8d, 01 = 22), and the chip brings the holder home.
- The panorama (a standard holder with its bars cut, two pictures at 1200): only wider windows inside the same range
  of about 10 in; no pass goes farther than the strip of six frames.
- Once a load failed (`-230338-open`): the home sensor did not clear on the first move and VueScan pushed the holder
  out by 3090 steps instead of the second move, as the Mac driver's rule has it.

Not settled: which of 0x0c, 0x19 and 0x32 bit 5 switches the infrared light; which shading table is for which line;
what the flash counter counts; the vendor's separate infrared pass and its scaling factors.

### The system clock (read 2026-12-18)

Read by an agent in the vendor's driver (Ghidra, both versions), the recordings and SANE's headers for the GL124 and
GL846; no datasheet of the GL126 was found. Its notes: `local/notes/clock/clock.md`. Nothing was sent to a scanner.
**[mac]** **[trace]** **[sane]**

- Reg 0x0b bits 7-5 are `CLKSET`: 24, 30, 40, 48, 60 MHz = 0-4, from the 12 MHz crystal by a PLL; bit 3 `ENBDRAM`,
  bits 2-0 the memory size. 4c = 40 MHz (the 135's scan), 6c = 48 MHz (start, idle, moves), 8c = 60 MHz (the
  135i's scan). The driver always sends the clock as three writes: reg 0x0b and the two requests 0x8c at index 0x10
  (system clock) and 0x13 (AHB clock), 0a-0e for 24-60 MHz. What `optiscan/session.py` calls `_end_access(0x0D)` and
  `_end_access(0x0C)` is this switch, to 48 and back to 40 MHz, not the end of a buffer access.
- A pixel is 16 clock cycles in scan mode (reg 0x06 = f8); `LPERIOD`, the motor tick and the pulses of the sensor and
  the converter are counted in pixels or cycles. The vendor rescales nothing for the clock but the motor tables
  (built in steps per second and divided by the tick). So a faster clock is the same scan played faster with less
  light in a line: the 135i is faster only because its line of 14000 ticks lasts 3.73 ms instead of 5.6 ms. Its
  white target is lower too (`LINEGAIN` 0xd600 against 0x14000); corrected for that it gets about 1.15-1.25 times
  the light of the 135 in a millisecond (one unit of each, the same lamp board) and about 0.8 times in a line.
- For quality the clock gives nothing that `LPERIOD` does not: the dark noise (28 counts) comes from before the
  amplifier, the AD9826 adds about 3 LSB and runs at half its rated rate at 40 MHz. The longest line has no clock
  limit; the shortest is about 10400-10500 pixel times at sensor speed 1 (4.2 ms at 40 MHz, 2.8 ms at 60 MHz), and
  no `LPERIOD` below 14000 was ever sent. The vendor's 14000 is a choice of exposure, not a minimum.
- The 135 can very probably run at 60 MHz (same chip, converter and tables) with motor tables at the 266 ns tick:
  a strip in about 135 s at 0.82 of today's signal to noise. That is speed only, and the motor tables are in ticks,
  so the 135's own tables at 60 MHz would drive the moves 1.5 times too fast. Not tried; not planned.

### The 135i recordings worked through (2026-12-18)

The questions the recordings of both owners could still answer, read by an agent with scripts (kept with its full
notes in `local/notes/135i-stageA/`, not in the repository) and checked against every pass on record. **[trace]** **[mac]**

- **Line buffers**: regs 0xe0-0xf7 and 0xd0-0xd2 do not follow the window. They are a memory layout fixed per
  program and mode by the number S of 0x2000-byte banks for shading (vendor `CScan::SDRAMPreSetting`): banks 0-9
  motor tables, shading from bank 10 (0x10014000), then six line buffers; `first = 40 + 4 S`,
  `seg = (16384 - first) // 6`, pair k = `first + k seg`, 0xf8 = 05. S: 135 Mac driver 8; 135i Mac driver 32;
  VueScan plain 16; VueScan Toggle 32 with 0xd1 = 1a (the second table at bank 26, 0x10034000). Fits 539 of 539
  scan starts in 32 recordings.
- **MAXWD and BUFSEL** are the only two that follow the width: `MAXWD = 4 seg - 1 + pixels // 2` when the scan
  being prepared is above 2400 across, else `pixels // 4` (the 135's "pixels / 2 + 10871" is the first case);
  BUFSEL is the vendor's `SetBUFSEL` with FWDSTEP 0 (84 of 84 passes with the motor).
- **Motor tables**: every scan table is `motor_tables.curve_table(266, fast=False, curve=(30, 2500, 180),
  slowest_period=P)`, the tick the integer 266 ns (16000 / 60 cut); the fast tables 58823..800 and 55285..751 are
  the same curve with `back_ratio=50` and twice the tick (500, 532). The 55285..751 table is the Mac driver's too.
  Fast moves top out at 5000 half steps a second (the 135: 4800).
- **Toggle shading**: both tables of 63192 bytes are rebuilt exactly by `optiscan/shading.py` as it is, from the
  even lines (infrared) with targets 0xf000 x 3 into the first table (reg 0xd0) and the odd lines (colour) with
  0x16000 x 3 into the second (0xd1); the other assignment fails. Three calibrations checked. White lines before
  gain: infrared 49649, 35596, 41955, colour 50359, 51519, 50800 (R, G, B) at the same front-end gains.
- **Channel rows**: one order in every mode and both programs, plain and Toggle: R lies 24 x dpi / 7200 lines
  after G, B as many before (2, 4, 6, 8, 12 at 600-3600; 24.5 at 7200; in Toggle in pairs): the 135's
  `frames.SHIFT`. Reg 0x32 bit 3 has nothing to do with it.
- **End of a Toggle pass**: VueScan reads whole requests without polling until it has about LINCNT - 80 lines
  (27 of 29 passes; two read one request more), then sends 0x8d while the chip is still scanning (0x101 = a5);
  plain passes read exactly LINCNT. Rule for ours: LINCNT = 2 x pairs + 80, read 2 x pairs lines, then 0x8d and the
  closing writes (0x03 30 then 20, 0x01 = 22, 0x15 = 80, 0x02 = 30, 0x19 = 00; never the 0x8b), no wait for SCANFSH.
- **What switches the infrared**: 0x0c = 01 with 0x19 = 08 (and 0xd1 = 1a) predicts alternating lines in 33 of 33
  passes that can be judged; the value written to 0x32 does not. The chip drives reg 0x32 bit 5 itself when
  `CNT0_EN` (0x19 bit 3) is set: with it clear the read bit equals the written one in 6831 of 6831 reads, with it
  set the bit reads 0 or 1 whatever was written. So bit 5 (`IRMASK`) is the light, as in the Mac driver's separate
  infrared pass; `CNT0_EN` is the line counter that flips it; `CCDLMT` = 1 makes a cycle of two lines and picks
  the shading table per line. The first line after the scan starts is always infrared.
- **Why Toggle is twice as slow**: an infrared line and a colour line each take one whole `LPERIOD` (14000 ticks,
  3.733 ms); nothing is set per line type. A pair is two periods and the motor covers one line of 3600 in it.

Not on record: whether the white lamp is dark during an infrared line (0x03 stays 30; the colour lines of a Toggle
pass are 1.13 times brighter than a plain pass, which hints that the lights overlap); a separate infrared pass
(bit 5 held, `CNT0_EN` clear, lamp off), known from the Mac driver only; whether the chip gives the last 80 lines (it does: the next section).

### The second recordings of the first 135i owner (read 2026-12-18)

A second run of the owner of issue 3 with the scanner tester 0.4.1: QuickScan Plus 2.8.8.2 (the first run: 2.8.8.1) on
the same Intel Mac, no USB error in any recording. Read from the logs alone: the image data (4 GB) were not fetched. The
logs are in `recordings/135i-schabert68/run2`. **[trace]**

- **The vendor's Mac program scans infrared as Toggle**, the way VueScan does: reg 0x0c = 01, 0x19 = 08, 0xd1 = 1a, and
  0x32 written bd (the plain pass: 95). One pass of `LINCNT` 72398 lines of 5256 pixels in 270.2 s, 3.732 ms a line:
  twice the plain pass (36219 lines in 135.1 s), as the section above says of VueScan. So both programs make the infrared
  scan by alternating lines; a separate infrared pass (bit 5 held, `CNT0_EN` clear), which the reading of the Mac driver
  promised, is on record nowhere.
- **The chip gives the pass to its last line**: the program read exactly `LINCNT` lines, 2283143328 bytes, where VueScan
  stopped about 80 short. `LINCNT` here is 2 x 36219 - 40.
- Before the Toggle pass the two calibration reads are twice as long: 2 and 256 lines for 1 and 128.
- The plain pass at 3600 and the pass at 1200 (12073 lines of 1752 pixels, 44.9 s, 0x32 = 9d) repeat the first run.
- **1800 dpi** is recorded for the first time, started by a button of the scanner: 18110 lines of 2628 pixels in 67.5 s
  (0x32 = 95). The other button scan is the one at 1200.
- The buttons recording holds five signals: Eject, Positive, Negative, Custom, the power button.

Not recorded again: the panorama holder (the step was skipped). Not looked at: the picture data, the calibration lines,
the closing writes of the Toggle pass one by one, the bytes of the buttons.

### The second recordings of the second 135i owner (read 2026-12-19)

Three archives from the owner of issue 5 (tester 0.5.1, Windows, USBPcap, no USB error in any recording), unpacked with
their image data into `local/owners/135i-alfonscarpio/run2` (the logs: `recordings/135i-alfonscarpio/run2`): VueScan
9.8.60 (a scan at 3600, a preview with infrared, a frame at 1200 with two exposures), the same frame with infrared at two infrared exposures,
and **Plustek's QuickScan Plus on Windows**, the vendor's program there for the first time (open and close, 7200,
600-1800-2400, a cut-up holder as a panorama, an empty holder, a cancelled scan). Read with scripts from the logs and,
for the exposures, from the picture data. **[trace]**

- **A longer exposure is a longer line period, and our code already makes it as VueScan does.** The frame at 1200 was
  scanned twice with no calibration between (`-082822-lock`; the owner set 1.781 and 3.6 in the program). The second
  pass differs from the first in `LPERIOD` 14000 -> 42000 (regs 0x7e-0x7f), regs 0x90-0x92 11000 -> 33000, `STEPNO` and
  `FASTNO` 23 -> 06 with the scan table cut at 7000 ticks instead of 2333, and `BUFSEL` 0d -> 03; nothing else but the
  port of the front end (0x51, 0x5e), and the gains were not searched again. The pass took 19.0 s for 6.4 s. These are
  byte for byte what `scan.pass_registers`, `scan.channel_period` and `scan.scan_table` make for exposure 3 at 1200 on
  the 135i's shape (`tests/test_135i.py`, `ALongerExposureOnRecord`, local). So regs 0x90-0x92 stay at 11/14 of the
  line period, whatever they are, and 0x8a-0x8f stay zero.
- **The light follows the line period**: over the middle of the frame the median of green went 9053 -> 26280 (x 2.90)
  and of blue 6348 -> 17811 (x 2.81); red, 22408 before, clipped in 53 % of the pixels. It is the only pass of a 135i
  on record with a period other than 14000. VueScan made x 3 of the owner's 1.781 -> 3.6; how it rounds is not known.
- **VueScan's infrared exposure is not a scanner setting.** The Toggle frame at 1200 with the infrared exposure 1 and
  then 2 (`-094814-lock`): the two passes differ only in the value written to reg 0x32 (bd, b5: bit 3, which the row
  order does not follow, and bit 5 is the chip's own in Toggle) and in the front end's port; both took 14.1 s, and the
  infrared lines read 52869 and 52921 (median, red), the colour lines 22031 and 22020. Whatever the setting does, it
  is done in the program.
- **The preview with infrared** (600, `-082425-irpreview`) is the Toggle pass again: 0x0c = 01, 0x19 = 08, 0xd1 = 1a,
  2178 lines of the whole line. Nothing new.
- **QuickScan Plus on Windows sends what VueScan sends there**, not what its Mac version sends: a whole holder is
  10.007 lines a dpi (6005, 12009, 18013, 24017, 36025 and 72053 lines at 600, 1200, 1800, 2400, 3600 and 7200; the
  Mac program: 12073, 18110, 36219), of 5256 pixels (10512 at 7200). Against its pass at 3600 the others change only:
  2400 the line count, `BUFSEL` and the step count (0b); 1800 and 1200 also `DPISET` (600, 400), `MAXWD` and the
  steps (12, 23); 600 also 0x32 = 8d, 0x3b-0x3c = 02 00 and steps 75. The table of "Recordings of a 135i with VueScan"
  holds for the vendor's program as it stands.
- **The vendor's 7200** is sensor speed 1 as VueScan's: 0x32 = 15, 0x18 = 10, 0x52-0x57, 0x5a-0x5b and 0x70-0x73 as
  `session.SPEED1`, **0x1d = 01**, `LPERIOD` still 14000 and steps 02: 72053 lines in 537.9 s, 7.47 ms a line, twice
  the line period. So 0x1d = 01 goes with a line of two periods in both programs' whole-holder 7200. The program read
  the pass to its last line; the capture lost 0.8 GB of it again (1585 of 9007 reads logged with their tail only).
- **A cancelled scan ends as a whole one** (`-094146-cancel`, 3600, stopped after 15104 of 36025 lines, 0x101 = a5):
  0x8d, 0x03 = 30 then 20, 0x01 = 22, 0x3a = 00, 0x15 = 80, 0x02 = 30, 0x36 = fc, 0x33 = 0e, 0x03 = 10 then 00, the
  flash counter, 0x32 = 99: the same requests in the same order as after the last line of the empty-holder scan. The
  chip then takes the holder home by itself: 0x100 read 77 for 3.2 s, then f3 and f0, with 0x101 = e8. The program
  sends no move. This is the stop in a pass that was missing from the vendor's side.
- **The flash counter is the vendor's own**: QuickScan writes the two bytes with wValue 0x8b after every pass as
  VueScan does, a cancelled pass too, one bit cleared a pass (fe, f8, e0, c0, 80, 00 over the sitting, then the next
  word, address b2 -> b4, as feff). A count of scans. Our driver still never sends it.
- **An empty holder and a holder with its bars cut** are scanned as any other: the same calibration and pass at 1200,
  12009 lines; the program does not look for film and cut the long picture into six frames. Opening the program on a
  scanner already started writes no table: it loads the holder (6690 forward, 71490 back) and waits.

Not in these archives: a preview with infrared by QuickScan Plus; any of this from the vendor's Mac program, the one our
sequences follow (7200, 600, 2400, a cancel, an empty holder are on record from Windows programs only).

### Infrared lines of a 135i read for dust (2026-12-18)

The infrared pass of the section above (`-230855-infrared`) cut into its two pictures and given to
`optiscan/picture/infrared.py`, until then tried on made-up data only. The reads of 497664 bytes (16 lines of 5184
pixels, 3 channels, 16 bits) are the image; the even lines are infrared, the odd ones colour, 5280 pairs. The script
and the pictures are in `local/owners/135i-alfonscarpio/ir/`. **[trace]**

- **The chip does not put the three channel rows on one line**, in this mode or the plain one; VueScan does it in the
  program. Measured on film detail, R[y + d] lying on G[y]: the infrared pass, colour and infrared lines alike, red
  +12 and blue -12 lines (pairs), as the 135's `frames.SHIFT` (24, 12, 0); the plain pass at 3600 the same (first
  written here as red -25, blue +25: the reads of that recording's preview at 600 had been taken in with the pass,
  which turned the channels round; corrected the same day, see "The 135i recordings worked through").
  Averaged without the shift, every speck of the infrared picture is three specks 12 lines apart, and the colour
  picture has coloured edges along.
- With the rows shifted the infrared lies on the colour within a pair along. First written here as 3 pairs (a
  correlation of line differences over the whole frame); the 700 specks matched one by one in "The stored infrared
  pass and the marks of the Dust window" give 0.5 to 0.9 pairs, and that is what the editor uses.
- Clear film reads about 53400 (95th percentile), the holder about 900. Column levels taken over the whole pass
  made the holder's own columns "clear" and marked its noise as dust: 1.0 million of the 1.15 million sure pixels
  were holder. Now `film_area` (infrared above half the clear level, 15 pixels of border left out) is all that is
  looked at.
- Grain and noise of the infrared over film, after dividing by the mean of 31 x 31 pixels: 0.8 % (robust sigma).
  0.07 % of the film's pixels are below 0.95, 0.01 % below 0.9. The thresholds of the made-up data (sure 0.75, maybe
  0.92) found the one large speck and missed the hairs and small specks that the infrared picture shows plainly.
  With sure 0.93 and maybe 0.97: 765 places on the frame, the hair and the specks marked where the infrared picture
  has them, checked by eye on a crop of 1400 x 1400 pixels. Small faint specks stay unmarked.
- Not done: the repair from this mask judged on the frame; other frames and films; the order of the channel rows in
  the passes at other resolutions and at 7200.

#### The stored infrared pass and the marks of the Dust window (written 2026-12-18)

No scanner was asked; the one frame of the section above is all the real data. **[trace]**

- **The format.** A scan of a 135i keeps `infrared.raw` beside `pass.raw`: uint16 little-endian, one value per pixel,
  the lines and the width of `pass.raw` (5184 by the author's decision of 2026-12-18). `pass.raw` holds the colour
  lines as the chip sent them, the three rows not on one line, exactly as a pass of the 135 (`frames.shift` puts them
  there when a frame is cut). `infrared.raw` has that done: line y is the mean of the three infrared channels at the
  place where the colour picture has line y, the line the frame windows count in (blue's stored line). So a window
  cuts the same film out of both files and the colour path does not know that the file is there.
  `infrared.toggle_split` and `write_toggle` (optiscan/picture/infrared.py) make both files from the lines of a Toggle
  pass, a block at a time; this is what the driver of the 135i has to call when it has one. No driver calls it yet.
- **How far the infrared rows lie after the colour rows** was measured again for this, on 700 specks of 12 to 400
  pixels, each cut out of the infrared and looked for in the colour row of the same channel: 0.5 (red), 0.7 (green),
  0.9 (blue) pairs later, the same along the frame; `TOGGLE_LATE = 1`. The "3 pairs" of the section above did not
  hold: with 3 the specks of the colour picture lay 2 lines after their infrared ones, with 1 on them. `infrared.aligned`
  is no witness here: on this frame it gave (1, 3), (-2, -2) or (-5, -3) for the same data depending on the piece it
  was given (its score has no clear top along a hair), so the Dust window does not ask it. The rows among themselves:
  red 12.05 to 12.17 after green, blue 12.03 to 12.26 before, in infrared and colour alike.
- **Across**, the colour speck lies 1.5 pixels to one side of its infrared one in the pixels below about 2900 and 1.5
  to the other side above about 3100, a step and not a slope; the cause is not known (two infrared lights at the two
  ends would do it for dust that lies above the film). Nothing corrects it: every mark is 3 pixels wider than the
  place.
- **Marks.** `infrared.window_mask` reads one frame window with 64 pixels around it (2.6 s for a frame at 3600) and
  `infrared.shapes` turns each defect into what a brush would paint: a compact one into a point with the radius that
  covers it, a long one into a line of points along it with half its width, a hair that folds back cut in two until
  the pieces are lines. On the frame: 722 places, 26 of them lines, no pixel of the mask left uncovered. The editor
  (app/dust.py) makes a Dust dot of a point and a Scratch stroke of a line, `"ir": true` on each, in the pixels of
  the exported frame; a checked Area is not made, since it would say that a person looked at everything inside.
  They are put into the record of a frame once, the first time the Dust window asks for it, and are marks like the
  hand ones from then on; "Redo from infrared" finds them anew in the place of the infrared marks that are left.
- **After the code review of 2026-12-18** (the numbers above are of the code before it):
  - The mask is worked in bands of lines from the mapped files (`infrared.mask_in_bands`): the film's level, the
    clear level of each column and the fit of the colours are found first from a few lines of the whole window, the
    rest reaches a known number of lines (50 for the film area, 168 for the local level) that are read with each
    band, and defects are joined across bands as runs of the whole picture. With the plain local mean the mask of the
    frame is the old one to the pixel. Memory that Python holds at the most: 250 MB for the frame at 3600 (before:
    980 MB, 2.3 GB of the process), 350 MB for a made-up window of 9900 x 10300 (a frame at 7200 and full width);
    time 2.5 s at 3600 as before, 19 s for the made-up 7200 window (the whole picture at once took 10 s and 5 GB:
    the bands read 336 lines of their neighbours each).
  - A defect wider than the box of 31 pixels was found only along its rim: the mean of the box took its middle for
    clean film (a strip of 60 x 200 pixels at 30 % had a fifth of its pixels in the mask), and one that let under
    half the light through and filled a box of 101 pixels was taken for the holder. Now the local level is the mean
    of the pixels that are not plainly dark (below 0.9 of the largest 8 x 8 mean within 100 pixels), from a box of
    127 pixels where the box of 31 has under a tenth of them, and a dark place with film all round it is film
    (`_local_level`, `film_area`). Such a strip and a disc of 80 pixels are marked whole. Left as it was: the middle
    of a defect wider than about 120 pixels, and a dark place that reaches the border of the window. On the frame:
    742 places instead of 751 (754 marks instead of 764), mask 158226 pixels instead of 143161; no place lost, none
    new, every added pixel on the rim of a place that was there (the mean no longer rises beside a defect), 91 % of
    them within 2 pixels.
  - The marks are put in once for every cut of the frame: `"infrared": {"places", "window"}` in its record names the
    window. The same window: nothing is looked for again, what the person rubbed out stays out. Cut anew: since
    2026-12-24 the marks go with the film, and only what was not looked through before is (`dust.Marks.follow`,
    `docs/editor.md`, Dust).
  - Black and white film (the scan's film is "bw") gets no marks by itself: silver is as dark in infrared as dust.
    Chromogenic film is clear in infrared but the editor cannot tell it from silver film yet; for it "Redo from
    infrared" puts the marks in on request.
- **Settings** (General, shown only with a 135i connected or a scan with `infrared.raw` open; `editor.json`):
  `infrared` (on unless false) and `infrared_mode`, "toggle" (lines alternate in one pass, the only way recorded) or
  "separate" (a pass of its own on the way back, never tried). `scanner.infrared_choice(scans, model)` in
  app/scanner.py is where a scan of a 135i has to read them; nothing reads the mode yet. Off, the Dust window puts
  no marks in by itself.
- The stand-in scan `local/scans/135i-ir-20261217` (not in the repository) is that frame cut with `write_toggle`.
- Not done: the repair from these marks judged by eye; a second frame; other resolutions (the lag is of 3600 only).

#### A second look for small dust (2026-12-27)

No scanner was asked: stored scans of two owners' 135i and an 8200i, 13 frames. **[trace]**

- **What is missed.** The infrared picture is soft by itself. A speck of 4.5 x 4.5 pixels in the colour (3600 dpi) is about 9 lines by
  11 pixels wide in the infrared, and as much paler; the vendor's Toggle at true 3600 is no sharper across (11.3) and little along (7.3
  to 8.3). So most specks under 30 um stay above the levels 0.93 and 0.97, and an infrared pass at 3600 in place of 1800 brings
  only 4 to 19 % more places. Lower levels alone mark the noise.
- **What is asked instead** (`infrared._faint_specks`). The colour picture says where a small spot is dark in all three colours, more than
  0.15 in the logarithm, 3 to 120 pixels large. Dust and grain and fine detail all look so. Then the infrared is asked at that place
  only: the light the spots hold back, blurred as the infrared is, foretells what a speck would show there, and the
  infrared over 31 x 31 pixels is compared with it. Taken is what shows more than 0.8 of what is foretold, alike by more than 0.55.
  Dust answers 1 to 2.5 times what is foretold, everything else about 0, with a gap at 0.5 to 0.8.
- **How many, and how many false**:

  | Frame | Places before | Places now | Added, counted for the check | Of them false |
  |---|---|---|---|---|
  | A1 | 551 | 840 | 292 | 14 |
  | A2 | 441 | 717 | 279 | 1 |
  | A3 | 411 | 899 | 495 | 4 |
  | A4 | 793 | 1836 | 1063 | 20 |
  | B1 | 741 | 1372 | 631 | 4 |
  | C1 | 144 | 232 | 89 | 0 |
  | C2 | 1118 | 1931 | 824 | 10 |
  | C3 | 927 | 1528 | 601 | 12 |
  | D1 | 737 | 1110 | 349 | 7 |
  | D2 | 209 | 461 | 246 | 2 |
  | D3 | 95 | 173 | 77 | 0 |
  | D4 | 143 | 247 | 100 | 2 |
  | E1 | 508 | 712 | 208 | 7 |

  A, D, E: a 135i, infrared at 1800 (D: colour at 1800, its infrared first laid on the dust as the program does for new scans); B: the
  vendor's Toggle of another 135i at 3600; C: an 8200i, infrared at 1200 with `LOW_LEVELS`.

  False marks were counted two ways: by chance, with the infrared moved 60 lines or pixels aside (four ways), and by a control
  that dust cannot pass, spots *lighter* than the film in the colours and in the infrared. Of all 13 frames 1.6 % (83 of 5254). A second
  reckoning, the colour against its own infrared mirrored or turned, gave 0.9 to 1.2 %; of 120 added marks looked at none was clearly
  false and about 6 were doubtful. The settings were
  first chosen on frames A to C and tried on D and E; the last of them (the window, the likeness) on all 13.
- **The first look is as it was.** A spot within 5 pixels of one of its marks is left to it, and what the second adds has a value of its own in
  the mask (64). It reads the same
  lines, so the first look's mask is that of 0.3.5 to the last pixel on all 13 frames.
- **What it costs**, on an M3: a frame's marks are found in 1.0 to 1.2 s, before in 0.6 to 0.8; the repair of three
  frames took 8.6, 14.7 and 17.6 s, before 8.0, 12.7 and 15.8, with 792, 2036 and 1907 marks for 516, 989 and 1109. No more memory.
- **Where it is not used**: a colour picture coarser than 1800 dpi, which does not show such specks.
- An infrared picture that does not lie on the colour (scans of the first versions, up to 140 lines off) gets next to nothing from it.
- **Found on the way, older than this and left as it is**: `CELL` is named twice in `infrared.py`, 8 for the level of the film and 24 for
  `_borne`, and since 0.3.0 the level is worked with 24. It then reaches 351 lines and a band is read with 168, so the marks hang a
  little on the bands (0 to 2600 pixels of a frame). With 8 they do not, but a band of film under the edge of two frames is marked wrongly.
- Not known: other films than colour negatives; a scan at 7200 and one whose infrared is at 600 (only made-up film at 7200).

### The 135i's own sequences (written 2026-12-19)

**On an owner's scanner** (2026-12-20, Scanner Tester 0.6.1; `recordings/135i-schabert68/run4`): whole scans at 1200
(12073 lines, pass 45.1 s, way home 15.3 s) and 3600 (36219 lines, 135.2 s, 15.3 s), then the quit and the eject (0.88 s
each). The load took the holder in 3 times of 5; twice reg 0x101 read f8 for f0 after the way in (the holder still on the
home sensor), as in "Two loads that failed"; cause not known. The scan with infrared came as far as the white lines (infrared
48300, 34100, 37900; colour 50800, 51300, 51500) and gave up there: reg 0x100 read f1 and 0x101 dd 0.5 ms after the scan bit was
cleared, where the recording has f0. It now waits for the chip (`Scan._white_lines_end`). A scan given up there leaves the
holder inside; `start.BringOut135i` (`out`) is written for it, for a scanner switched off and on with the holder in it (gpio
01, reg 0x101 = 48, 0x32 = c6). It brought the holder out there on 2026-12-21 (below).

**A stop in a pass of a 135i** (written 2026-12-20; ran on the first owner's scanner on 2026-12-21, at line 3728 of a whole
scan and twice in a preview, the holder home each time; `of135i.Run.scan`, `cancelled` and `stop_at`).
Three recordings of QuickScan on Windows have one (`recordings/135i-alfonscarpio`, `*-cancel.log`). After it ends the
read (0x8d) the program sends what it sends after a last line; reg 0x02 keeps AGOHOME and the chip brings the holder home:
reg 0x101 a5, 81, then e8 once it is there (f8 after a whole pass: "scan finished" stays clear), reg 0x32 = 95. Our end of a
whole pass, sent early (`Scan._cancelled_home`), leaves every register at the recorded value; the order differs as the Windows
program's does from the Mac's. In two of them the program was then closed: the quit is the one after a whole scan, reg
0x101 reading e8, c9, e9, e8 (`quit.Quit135i`, `cut`), and writes the same up to the end of its move. The stage is "scan stopped":
the quit starts from it, the eject by analogy, and with the step `again` the next scan ("A second scan in a session" below).
Not on record, and so not done: a stop before a sixth of an inch of the pass (a 135 whose holder had not left the home sensor
read c8). A wish to stop waits for it, in the vendor's scans (`of135i.CUT_FROM_DPI`: 600 lines at 3600) and in the editor's
passes (`Driver135i._may_stop`, 50 lines at 300). The scan with infrared is stopped the same way, which no recording shows. In
the editor's passes (`framescan`) a preview or a frame that stays is ended by a short pass home; on the owner's scanner that
left reg 0x101 = f8 and 0x32 = 95, the stage "after scan". A backward pass that itself runs home (0x02 = 34) is not ended early
on a 135i: the stop is taken up when the holder is there.

The vendor's sequences for a 135i, written next to the 135's from the recordings of the first owner (QuickScan Plus
2.8.8.1 and 2.8.8.2, the same scanner, 2026-12-17 and 2026-12-18) and replayed against them transfer for transfer
(`tests/test_135i.py`; the logs are in `recordings/135i-schabert68`; what needs their image data is skipped where
`local/owners` is absent). What was added on 2026-12-22 (later scans, the load after an eject, the other resolutions) is in
`tests/test_135i_second.py`, against all three owners' logs. What has run on a real 135i: "Everything on an owner's 135i"
below, and the table in `docs/plan.md`, item 3. **[trace]**

What a model is sent differently sits in two places: `models.Profile` (start-up table, reg 0x13, the fast table of
the start-up clock) and `session.Shape` (everything from the scan request on). The 135's values are the defaults and
its trace tests pass unchanged.

- **Cold start** (`start.ColdStart135i`; two recordings from power-on, both with no holder at the slot). The driver
  reads the gpio (00), reg 0x37 (15) and reg 0x101 (40), and 0.85 s later writes the start-up table once: the 135's
  with reg 0x35 = fb, 0x37 = 15, 0x3b = 00, 0x3c = 00, no reset write (reg 0x0e) before it, and reg 0x13 = 0d at the
  end of the access (the file's `SDRAMRefreshTime`; the 135: 0f). Then lamp off, the front end (the 135's values), the
  standby bit pulsed with no pause, the two sensors read as on the 135 (reg 0x101 d8 with the home sensor selected,
  d0 with the loader's), the interrupt bit of reg 0x32. No second pass of the table and no move. Reg 0x32 reads 03,
  05, 03 where the 135 reads 9b, 99, 9b: bits 7, 4 and 3 are clear on a 135i from power-on.
- Reg 0x37 is written back as it was read (see "The start of a scanner the program had closed on" below). Regs
  0x01 and 0x03, which the 135's check reads, are on no recording of a 135i. Our own reads of the first owner's scanner
  just switched on (every one of 2026-12-19 to 21) give reg 0x01 = 00 and 0x33 = 06; the start writes 22 and 8e there, so
  the two tell a scanner that was never started whatever reg 0x101 reads (`of135i.NEVER_STARTED`). **[hw]**
- **With a holder at the slot of a scanner just switched on** (reg 0x101 = 48) QuickScan Plus is on no recording. VueScan is,
  on the second unit (`usb-20261217-230338-open.log`, read 2026-12-22, 35.29 s; reg 0x100 = f0, 0x37 = 15): the start-up
  table, then the start-up move as from a holder left at the slot, reg 0x101 = d8, d9, f9, f8, 1.60 s, reg 0x32 = 1f.
  `start.BringOut135i` (the step `out`) writes the same in the same order; that program writes besides 21 to reg 0x37, 0f to
  0x13 and 10 before 00 to 0x03, and leaves out regs 0x114 and 0x115. It ran on the first owner's scanner once (2026-12-21:
  48 and reg 0x32 = c6 before, f8 and 1f after). **[trace, hw]**
- **A byte 08 can wait with nobody at the slot**: in that recording it came at 36.988 s, 4 ms after the last write of the
  start, and the load it set off at 37.5 s missed the holder (f8 after the way in). In our logs of the first owner's
  scanner (2026-12-19 to 21) 19 loads went by a byte that was already waiting, 6 of them missed by the rollers; 6 by a byte
  that came 1.75 to 15.7 s after the wait began, none missed. Few enough to be chance. `of135i.Run.load` now drops what
  waits and asks for a holder that already stands there to be taken out and pushed in again.
- **Load** (`load.Load135i`; two recordings after a start with no holder, one from power-on and one warm). 509 ms after
  the byte 08: the 135's two moves, 6690 half steps in (1.60 and 1.61 s, reg 0x101 d9, d1, f1, f0) and back to the
  home sensor (1.03 and 1.15 s; d1, d9, d8), with reg 0x32 read 07 for the 135's 9f. The registers of the way back
  go with reg 0x1c first, the four writes after the load are sent twice with reads of regs 0x31 (f7), 0x100 (f0) and
  0x101 (d8) between, and reg 0x32 = 05 is written last.
- **The fast table** of every move with the start-up clock is 58823 ... 800: `curve_table(500, fast=True,
  curve=(30, 2500, 180), back_ratio=50)`, six uploads of the first recording equal to the byte; with the scan clock
  55285 ... 751 (tick 532).
- **Quit with no scan made** (`quit.Quit135i`): the 135's quit with reg 0x32 read 05 (03 with no holder), the move of
  3090 half steps out in 0.88 s; with no holder ever pushed in the same writes without the move.
- **The session at 3600** (`session.after_load(cal, models.OF135I)`): scan request, the five front-end shots, 128
  dark and 128 white lines, the pass of 36219 lines, the return and the quit are the 135's transfers in the 135's
  order, with these values of the 135i (`session.SHAPES`), and both recordings of a plain pass come out of it
  transfer for transfer:
  - the scan-mode table with reg 0x0b = 8c, 0x15 = 90, 0x3b-0x3c = 00 01, 0x90-0x92 = 00 2a f8, reg 0x1c written
    first; the second end-of-access value 0e (the 135: 0c);
  - the front end reset to gain codes 1c and offsets 80; reg 0x32 = 95 (and 97 with the loader's sensor);
  - regs 0xd0-0xf8 for 32 banks of shading (`session.buffer_layout(32)`; 8 gives the 135's block);
  - `MAXWD` 10807 + pixels / 2 in each shot; the shading lines and the pass 5256 pixels wide (reg 0x87 = ab), the
    front-end shots 512 and 5184 as on the 135;
  - reg 0x1d = 01 for the dark and the white lines; regs 0xa5 and 0xab 04 for the white lines and 06 for the pass
    (the 135: 05 and 03); reg 0x2b = 1f for both;
  - the shading table 64072 bytes announced, sent as 64000 and 512; image reads of 16 lines of 31536 bytes;
  - the scan table `curve_table(266, fast=False, curve=(30, 2500, 180), slowest_period=7000)`;
  - after the last read reg 0x01 = 22 is written before the bulk reset (1.8 s before it in the recording of
    2026-12-18); 0.8 s after the scan bit is cleared, the holder still on its way home, reg 0x3a = 00 and reg
    0x15 = 80 (the shutter bit cleared) before reg 0x02 = 30, and reg 0x03 = 00 after the four writes that follow
    a move.
- **The scan that measures and drives** (`calibrate.FrontEnd` and `scan.Scan` given a 135i, 2026-12-19): the 135's
  classes on `session.shape(model)`, with the levels of the 135i's file (`LINEGAIN` 0xd600, `PIXELGAIN` 0x14000,
  0x14800, 0x15600). Both recordings of a plain scan are replayed with every read and pause, from the first read
  of the request to the holder at home (`tests/test_135i.py`, `ScanMatchesRecordings`); the logs have no image
  data, so the lines are the test's own and the front-end codes are let through. A 135i is given the vendor's scan
  only: half steps, 3600, exposure 1, the vendor's levels; anything else raises before a transfer. What the
  recordings show beyond the table above:
  - five reads of reg 0x101 (d8) before the request, a pause of 9 to 16 ms after the first;
  - 69 and 125 ms between reg 0x03 = 30 and the read of reg 0x31: the program's own time, not a pause of ours;
  - after a shot the wait for reg 0x100 as on the 135 (f3, f1, f0 over 25 ms, one more read, 12 ms) in the second
    recording; in the first reg 0x100 reads f0 at once after every shot and the driver goes on with neither the
    second read nor the pause (`FrontEnd.settle`). The registers sent are the same in both; why the scanner
    counted on in one and not in the other is not known;
  - regs 0x7d-0x7f read back (00 36 b0) between the registers of the pass and its start;
  - the pass: 36219 lines in 135 s (a line of 14000 ticks of 266 ns), read in 57 ms pieces;
  - the end: the program sent it 3 and 7 s after the last data (the holder was already coming back: reg 0x101 =
    f5 at the bulk reset), ours follows the data at once as on a 135. The program does not wait for the holder: it
    writes the registers above with reg 0x101 = f1 (motor on, lamp off, the loader's sensor clear) and then only
    watches as it does when idle, regs 0x31 and 0x100 every 0.9 s and reg 0x101 (f8) once reg 0x100 reads f0.
    `Scan._return_135i` does the same and stops the motor if the holder is not home 25 s after the last data; it
    was home after 15.0 and 15.6 s (the 135: 15.4).
- **Quit after a scan** (`quit.Quit135i(after_scan=True)`; both recordings): reg 0x101 reads f8, reg 0x32 reads 95
  both times, the move goes with the 135's short register line (regs 0x02, 0xae, 0xaf, 0x3d-0x3f) and the fast
  table of the scan clock, 0.88 s. In every quit with a move the last standby write comes 0.85 s after reg
  0x09 = 00.

- **The start of a scanner the program had closed on** (`start.ColdStart135i`, `start.start_kind_135i`; written
  2026-12-19). The vendor's program sends its start at every opening, whatever the scanner is in; eight of the
  eleven recordings begin on a scanner that was not switched off. Reg 0x37 is written back exactly as it was
  read (15, 35, 95, b5: bits 5 and 7 stay set after scans until the power goes). With no holder (reg 0x101 = d0,
  one recording) the transfers are those from power-on. With the holder left at the slot by the quit (reg 0x101
  = f8, seven recordings): reg 0x101 reads d8 after the table, reg 0x32 reads 1f and 1d, and the start-up move
  follows: reg 0x09 = 08, regs 0x02, 0xae, 0xaf, 0x3d-0x3f (6690 half steps), the fast table of the start-up
  clock twice, 1.60 s (d9, f9, f8), reg 0x09 = 00, reg 0x32 = 1f. Ours starts from these three states and no
  other; the driver's check (`of135i.stage`) also wants reg 0x31 as the quit leaves it (77 with the holder, 7f
  without), so that a scanner in an open session is never started again. This is the one place where a 135i is
  sent what a 135 must never get ("Safety": the start-up block to an initialised scanner).
- **The load after that start** (`load.Load135i(warm=True)`; three recordings): reg 0x101 = f8 and reg 0x32 = 1f
  before the moves, the registers of the way in are the long line of the way back (reg 0x1c first, `LPERIOD`
  30000, `EXPR`-`EXPB` zero), and after the four writes that follow the load the program only reads regs 0x31,
  0x100, 0x101. In seven other recordings (the program opened by a button of the scanner, or with infrared set)
  it wrote a whole register table with the way in and the lamp came on with the load (reg 0x101 = dc), the
  135's "lamp on with the load". All seven are in a session with no scan in it yet, two of them right after an eject
  (`180701-buttons` 87.5 s, `173132-buttons` 54.0 s). That form is not written: the eject of a holder just loaded leaves
  reg 0x101 = f8 and 0x32 = 1f, from where the warm load goes.
- **1200 dpi** (`session.shape(model, 1200)`, `scan.Scan(dpi=1200)`; two recordings of a first scan of a
  session, the same to the byte): a line of 1752 pixels (regs 0x2c-0x2d = 400; the window regs stay) and 12073
  lines in 45 s; `MAXWD` 10807 + pixels / 4 in every shot; reg 0x1d = 00 for the still lines; regs 0xa5, 0xab =
  23 and reg 0x2b = 14 for the pass, which `scan.step_count` and `scan.buffer_select` give from the scan table
  (step period 2333, the holder three times as fast), as they give 06 and 1f at 3600; 0b and 0d for the white
  lines. The shading table is 21352 bytes announced. A read request asks for as many lines as fit 0x80000
  bytes: 49 (16 at 3600, on the 135 too). The replay with reads and pauses passes on both.
- **The other resolutions** (`session._DPIS_135I`, written 2026-12-22; 7200 is behind the step `ultra` besides; none of 600,
  1800, 2400 and 7200 was sent to a scanner). The third owner's `ladder` (600, then 1800 and 2400 as later scans) and `top`
  (`recordings/135i-jlwilliamsomaha`) are replayed with their reads and pauses. `MAXWD` = 10807 + pixels / 4 up to 1800,
  pixels / 2 above. At 600 regs 0x3b-0x3c are 02 00.

  | dpi | pixels | lines | step period | regs 0xa5, 0xab | reg 0x2b | lines a read | pass |
  |---|---|---|---|---|---|---|---|
  | 600 | 876 | 6037 | 1166 | 75 | 10 | 99 | 22.6 s |
  | 1200 | 1752 | 12073 | 2333 | 23 | 14 | 49 | 45 s |
  | 1800 | 2628 | 18110 | 3500 | 12 | 18 | 33 | 67.6 s |
  | 2400 | 5256 | 24146 | 4666 | 0b | 27 | 16 | 90.1 s |
  | 3600 | 5256 | 36219 | 7000 | 06 | 1f | 16 | 135 s |
  | 7200 | 10512 | 72441 | 28000 | 02 | 2f | 8 | 540.8 s |

- **7200** (`163231-top`; the second unit has it twice, `215647-top` and `091429-top`): both rows of the sensor, a line over two
  line periods, reg 0x1d = 01 (02 for the still lines), 4 lines more than the lower resolutions' rule gives, 4 568 998 752 bytes.
  One shading table serves both rows, sent to the place it has at 3600: 128144 bytes announced, sent as 128000 and 512.
- **The eject by the button** (`quit.Quit135i(standby=False)`; one recording): 0.5 s after the byte 44 the
  sensors and the move of the quit (3090 half steps, 0.88 s), without the two lamp-off writes before them and
  the standby after; the program then waits for the next holder. There the lamp was on (reg 0x101 dc, dd, fd,
  fc) and the register line of the move carried `EXPB` of an earlier scan (regs 0x91-0x92 = 2a f8); ours sends
  the quit's line (zeros) and takes the status with the lamp on or off.
- **A second scan in a session** (`session.later`, `after_pass=True` of `calibrate.FrontEnd`, `scan.Scan` and
  `toggle.ToggleScan`; written 2026-12-22 behind the step `again`; sent to no scanner) calibrates anew and differs from a
  first one in two things. The scan-mode table goes in rising order, regs 0x90-0x92, 0x03, 0x31, 0x88 and 0x89 last and regs
  0x8a-0x8f not at all. Reg 0x2b of the shots before the white lines is reckoned for 8 lines where a first scan has 1; an
  earlier reading here took it for what the last scan had left. Reg 0x101 reads f8 before it and dc after the reset of the front end.
  - Replayed with reads and pauses (`tests/test_135i_second.py`): 1800 and 2400 of the third owner (`171152-ladder`,
    requests at 166.3 and 405.7 s), 1800 of the first (`190625-buttons`, 115.5 s), the scan with infrared on 5184 pixels of
    the third (`164515-bw`, 416.3 s, a pass of 270.3 s).
  - **After a scan that was stopped** it is the same from reg 0x101 = e8. One recording has it, VueScan on the second unit
    (`215104-plain`, 28.03 s); it is compared by the order of its writes, since that program groups and polls otherwise.
  - The vendor's program also makes a pass again with no new calibration (five times on the third unit, more on the
    second). Not written: it would save the 2 s of the calibration (166.3 to 168.2 s in that ladder).
- **Reg 0x32 after a scan** follows its resolution: 95 at 1200 to 3600 and after the scan with infrared, 8d at 600, 15 at
  7200 (the home sensor selected; 97, 8f, 17 with the loader's). The quit takes each (`163231-top`; `082425-irpreview` for a
  stopped scan at 600, from e8).
- **The load after a scan and its eject** (`load.Reload135i`, the step `reload`; written 2026-12-22, sent to no scanner). Four
  recordings of the second unit: QuickScan's `093954-empty` 6.21 s, `094146-cancel` 5.82 s and `093142-panorama` 7.49 s,
  VueScan's `221505-panorama` 92.2 s, the last two after a stopped scan. The eject leaves reg 0x32 = 9f. The load writes 9d,
  both moves with the long register line (`LPERIOD` 14000, regs 0x91-0x92 = 2a f8) and the fast table of the scan clock
  (55285 ... 751), in 1.61 s, back 1.15 s; reg 0x101 = f8, d9, d1, f1, f0, d1, d9, d8, or e8, c9, c1, e1, e0, c1, c9, c8 after
  a stopped scan; reg 0x32 is then 95 again (8d after 600). The scan that follows has the table of a first scan and reg 0x2b of
  a later one (`FrontEnd.loaded_again`; `093954-empty` 15.0 s, `094146-cancel` 11.8 s).
  - After a scan at 7200 the eject leaves reg 0x32 = 1f, as in a session with no scan. No recording loads from there; it is told
    by regs 0x7d-0x7f (0036b0 where 007530 stands otherwise), and the load is refused: the quit, then a start.

**From the command line** (`optiscan/of135i.py`, written 2026-12-19, first sent to an owner's scanner the same day). With
a 135i on USB `python -m optiscan` routes every command but `status` there:

- `stage` reads the gpio and regs 0x37, 0x31, 0x32, 0x100, 0x101 (and writes down regs 0x01, 0x02, 0x03, 0x09,
  0x33, 0x7d-0x7f, which no recording reads there) and names where the scanner stands: cold, "cold, holder", "brought out",
  warm, "warm, holder", started, "started, holder in" (the holder pushed in after a start from power-on and not yet
  loaded), "started, holder", "started, holder out", "not taken in", loaded, "after scan", "scan stopped", ejected, or
  other with the reason.
- `start`, `load`, `scan` (`--dpi` 600, 1200, 1800, 2400, 3600 or 7200, `--infrared` at 3600; then `quit` unless `--keep`),
  `infrared`, `eject`, `quit`, `out`, `session`: each is sent only from a stage a recording has it start from, and only if
  the step is allowed for the model. `of135i.steps_needed` says which steps a request takes: `again` besides from "after
  scan" and "scan stopped", `reload` for a load from ejected, `ultra` above 3600.
- **The gate** (`models.step_allowed`, `usbio.UsbIo.step`): a model that is not writable as a whole takes a
  step when it is in `models.PROVEN` for the model (after an owner's archive shows it ran) or the build names
  it in the environment (`OPTISCAN_TRIAL=start,load`: a trial build, one new kind of risk a build). `PROVEN` holds
  what ran on an owner's 135i and 8200i since 2026-12-22. The transport refuses every write to a 135i outside a named and allowed step.
- **The log of a run** (`optiscan/runlog.py`): every transfer of a step, the reads of the state before and after
  it included, goes to `usb-<time>-<step>.log` in the run's directory in the format of the usbtrace recordings
  (table uploads in `.log.bulk`, image reads by length, interrupt bytes, NOTE lines for the step, the stage and
  a transfer that failed), with `<step>.json` (states, the status trail, times, the reason of a stop) and for a
  scan `pass.raw`, `pass.json` and the calibration lines. That directory is the owner's archive of a trial;
  `tests/trace_io.py` reads the log as it reads a recording (`tests/test_of135i.py`).

**The 135's mechanics on a 135i** (written 2026-12-19 at the author's word: the two scanners move the holder the
same way, so the 135i is to make the same moves; ran on the first owner's scanner on 2026-12-21, "Everything on an owner's
135i" below). The passes and moves of
`framescan.FramePasses` (the preview at 300 dpi from the home sensor that leaves the holder at the far end, the
frames from where it stands, forward or backward, each with its exposure, the move to a frame, the short pass that
brings the holder home) run on a 135i's numbers (`scan.Scan.own`, `session.Shape`):

- The calibration is the vendor's for a 135i (its front end, its lines of 5256 pixels) with our levels: gain
  codes for half of full scale, the table level the vendor's own (`scan.flat`: a 135i's white lines are below
  full scale already), divided by the exposure of a pass; dark lines once more at every longer exposure, with a
  135i's dark registers. A pass asked of an open run at an exposure without dark lines gets the straight line
  through the two nearest (`FramePasses._dark_for`).
- The scan table and the registers of a pass are the vendor's arithmetic (`scan.scan_table`, `pass_registers`)
  on a 135i's tick (266 ns), motor curve (30, 2500, 180) and pass registers. Regs 0x90-0x92, 11000 of the 14000
  ticks of the vendor's line, keep that share of a longer line (`scan.channel_period`); what they time is not
  known. The vendor's read-back of regs 0x7d-0x7f before the pass expects the line period written.
- A 135i's line period is 3.72 ms where the 135's is 5.6. At exposure 1 a line of 300 dpi would want 6450 half
  steps a second, more than the curve's 5000: refused (`scan_table`). The preview is made at exposure 1.5
  (`framescan.preview_exposure`), which gives the 135's step periods to within a tick; 22.5 s.
- Fast moves in the step of `optiscan/moves.py` (eighth steps in the editor) with a table of 1024 periods by the
  vendor's arithmetic at the vendor's speed for a 135i (tick 532, back ratio 50: 5000 half steps a second, the
  135's vendor speed is 4800); `moves.percent` is not applied to a 135i.
- After a pass that comes home the vendor's writes for a 135i follow (`Scan._return_135i`: reg 0x3a, the shutter
  bit, the lamp off); the bit is set again before the next pass (reg 0x15 = 90, as the scan-mode table sets it).
  While an open run waits for the person the bit is cleared too (`FramePasses._rest`). Reg 0xa0 is written back
  to 09 after a return: the vendor's quit and eject do not write it and reckon their moves in half steps.
- One row of the sensor only, 300 and 3600 dpi: the passes over both rows (`widescan.py`) are not written for a 135i; at 7200
  there is the vendor's whole scan only.
- **In the editor** (`optiscan/driver135i.py`; `driver.Driver.connect` becomes it when the scanner is a 135i):
  the calls the editor makes on a 135, with the same results and files. Start, load, quit and eject are the
  vendor's steps above with their stage checks; Preview, the frames and the way home are these passes. The data
  goes on as lines of the 135's two rows (the first 5184 pixels, each twice) and is stored as 5184 pixels a line.
  Every call is behind the gate (steps `preview` and `frames` for the passes) and logged into `135i-logs` of the
  scans folder. A second run of passes with the holder home (another preview, frames after a way home) is calibrated as a later
  scan of the session and needs the step `again`; a load straight after an Eject needs `reload`; `out` brings out a holder the
  scanner was switched on with. Each has run on made-up scanners only. In a build without `again` and `reload` it goes as
  before: Eject, Connect, the holder in again.
- **What it is asked for** (`Driver135i.limits`): the frames at 3600 or 1800, no pass over the whole holder, exposure 8 at the
  longest; a pass planned longer is made at 8. At 300 dpi a pass at an exposure below 1.30 is made at 1.5: the steps up to
  speed go into one byte, and at 1.29 they are 256. What was changed is told in "notes" of the result, and each pass
  keeps the exposure planned under "asked". No exposure of ours above 2 has run on a 135i; VueScan's passes at 3 are on record.
- Where the pictures of the passes lie was taken from the 135 (`frames.PREVIEW_LATE`, `FAR_END_EARLY`, `PREVIEW_EARLY`) and is
  measured now for one run ("Where the pictures of a strip lie" below); the editor places the frames by the preview.

#### The scan with infrared (Toggle), written 2026-12-19

`optiscan/toggle.py` (`ToggleScan`, a `scan.Scan` on `session.shape(model, toggle=True)`), `scan --infrared`
on a 135i, step `infrared` of the gate. Sends every transfer of the one recording of the Mac program that has it
(`usb-20261218-185333-infrared.log`), from the scan request to the holder at home, with its pauses
(`tests/test_135i.py`: `test_the_scan_with_infrared`); the quit that follows is the one after a plain scan. Ran on
the first owner's scanner on 2026-12-21: 72398 lines, 291 s with the way home. What differs from the plain scan at 3600:

- Mode table `0x0c = 01`, `0x19 = 08`, `0x32 = bf`; clock block of 64 buffers, `0xd0 = 0a`, `0xd1 = 1a`, no `0xd2`.
- Every still shot is two lines, an infrared and a colour one (6144 and 62208 bytes); the first shot is
  `00d=01, 00d=05, 00d=07` with no pause before it. `MAXWD` = 4 x 2681 - 1 + half the pixels.
- Dark lines: `003=20`, `019=00`, reg 0x32 read and written back with bit 5 clear (the infrared light off),
  0.1 s, 256 lines; a dark table at 0x10014000, reads of 0x100 and 0x101, a second at 0x10034000.
- White lines: `003=30`, `019=08`, reg 0x32 with bit 5 set, 256 lines; two final tables: the infrared (even)
  lines for a white of 0xf000, the colour (odd) lines for 0x16000.
- The pass: 72398 lines (2 x 36219 - 40), 270 s, `0xa5 = 0xab = 03`, `0x2b = 1b`. After the return: `003=00`,
  reg 0x32 bit 5 clear, `019=00`.
- Ours where the recording does not tell: the level of a two-line shot is the brighter of its two lines, pixel
  by pixel (the recording has no image data, so which line the vendor's program takes is not known). On the same scanner
  ours came to the program's gain codes, 2d, 22, 26 (2026-12-21 against `185333-infrared` 52.78 s), so the reading holds;
  the offsets of the pass are 07, 15, 09 against 14, 20, 16. **[hw]**
- As a later scan of a session it is written too, with `again` ("A second scan in a session"). Only at 3600: no recording has it
  at another resolution.
- Files (`of135i.Run.scan(infrared=True)`): `toggle.raw` the lines as they came; `pass.raw` and `infrared.raw`
  split from it by `picture/infrared.write_toggle` where numpy is there.

#### An infrared pass of its own (written 2026-12-19, on no recording)

The author's word of 2026-12-19: infrared as a channel of its own, as fast as the dust allows; Toggle doubles a pass
at the colour's own speed and exposure, and the marks need no such resolution. No program on record makes the
vendor's separate pass (`NegativeIR`); what is here follows the reading of the Mac driver ("How the 135i scans
infrared": lamp off, reg 0x32 bit 5 set) and our own passes. Tested on the model of the scanner
(`tests/test_driver135i.py`, `AnInfraredPassOfItsOwn`); at 1800 it ran once on the first owner's scanner (2026-12-21, one
frame, forward; the round with its preview took 80.8 s). The other resolutions have not run. **[mac, hw]**

- **The pass** (`framescan.FramePasses`, a pass with `"infrared": True`, a 135i only): the lamp off (reg 0x03 = 20,
  also in the pass's own register lines: `Scan.lamp_line`), reg 0x32 read and written with bit 5 set, `CNT0_EN` and
  `CCDLMT` left clear, the status expected without the lamp bit; after the pass bit 5 is cleared. Forward or backward,
  from the home sensor, from a move or from where the holder stands, as any pass of the run.
- **Its resolution along is its own** (`"dpi"`: 400, 600, 900, 1200, 1800 or 3600, `framescan.INFRARED_DPIS`), in half
  steps below 3600; across it is always the whole line: `DPISET` is not touched, as in the vendor's 2400, which reads
  3600 across. Only the line count, the scan table, the step count and `BUFSEL` follow the resolution
  (`scan.pass_registers`), which is all that differs between the vendor's passes at 2400 and 3600.
- **Time is lines times the line period** (3.72 ms at exposure 1, whatever the colour's exposure is): the whole holder
  in 135 s at 3600, 67 s at 1800, 45 s at 1200, 34 s at 900, 22 s at 600, 15 s at 400; a frame of 5500 lines of 3600
  in 6.8 s at 1200. Toggle adds a whole colour pass at the colour's exposure: 135 s to a strip at exposure 1, a frame's
  93 s at exposure 3. Below 400 the holder would have to go faster than its curve (5000 half steps a second), and no
  line period under 14000 was ever sent.
- **Calibration**: no second gain search. With the lamp off after the dark lines, 128 lines more with bit 5 set, raw
  (`FramePasses._other_light`, the registers of the dark lines); the dark level is taken off them and the table of an
  infrared pass is made from them for a white of 0xf000 (`shading.PIXELGAIN_INFRARED`), uploaded before the pass and
  replaced by the colour's before the next colour pass. At the colour's gain codes the infrared white lines of an
  owner's Toggle calibration read 49649, 35596, 41955, so they fit the scale. The run takes these lines only when it
  is told to (`infrared=True`, or a pass of its first list asks; `Driver135i.infrared_separate` for the editor's run).
- **Files**: the pass goes through `Driver135i.strip_frames` as a frame does and is stored as `frame-N.raw` with
  `"infrared": true` and its `"dpi"` in `frame-N.json`, three channels as they came.
- **What resolution the dust needs**, reckoned on the one real frame (`local/scans/135i-ir-20261217`, Toggle at 3600):
  the infrared lines averaged k at a time along, the whole line kept across, one line's noise put back, the same
  thresholds (0.93, 0.97), against the 759 places found at 3600:

  | Along | Places found | Of their area | Extra places |
  |---|---|---|---|
  | 1800 | 86 % | 90 % | 22 |
  | 1200 | 78 % | 86 % | 7 |
  | 600 | 54 % | 68 % | 8 |

  Reduced across as well (the earlier reckoning) 1200 kept 57 % and 600 36 %: keeping the line whole costs no time and
  finds a third more. What is lost first are the faint specks, thinned out by the lines they are averaged with; looser
  thresholds find them again but mark hundreds of places that are not dust, on this arithmetic. A real pass has to
  settle it (trial T8).
- **How little light it needs**, on the same frame at 3600: the infrared lines given the noise of a line with a
  share f of the light and the gain to match, the same thresholds. f = 0.75: 98 % of the places, 77 to 140 extra
  ones; f = 0.5: 98 to 100 %, 176 to 686 extra; f = 0.25: 678 extra if all the noise is shot noise, the whole frame
  marked if it is the sensor's own. The chip's shortest line is about 0.74 of the vendor's (10400 of 14000 ticks)
  and none was ever sent, so a shorter exposure could save a quarter of the time at most and pays for it in false
  marks. **The infrared pass is made at exposure 1**, the vendor's line, whatever the colour's exposure; its time is
  set by its lines along alone.
- **In the editor** (`app/scanner.py`; Settings, General: "Infrared is taken in: Separate pass" and "Infrared
  resolution", `infrared_mode` and `infrared_dpi` of `editor.json`, `scanner.infrared_choice`): the resolutions offered
  are those of a scan, 3600 and 1800 (the author, 2026-12-19: no others; 7200 when both rows are written for a 135i);
  3600 is the default. `Station._infrared_dpi` tells the driver before the preview and before a run from the home
  sensor, so the calibration takes the infrared white lines; `framescan.from_where(..., infrared=dpi)` adds, after
  the last exposure of every run of frames, one pass over each frame by the infrared light, going the way the next
  exposure would ("infrared", "crossing", "pass_of_frame" -1: the live strip and the join of the colour passes leave
  it out). After the run `infrared_parts` makes of each such pass one value per pixel on the lines of the frame
  (`infrared.of_pass`: the channel rows put on one line by `frames.shift` of the pass's dpi, a backward pass turned
  round, every line held twice at 1800), `infrared_along` finds by the holder's bars how many lines it lies after
  the frame's colour part (`infrared.along_shift`; 0 when no bar is in the stretch), and `join_infrared` writes
  `infrared.raw` beside `pass.raw`, each frame at the lines its colour part was laid at. Frames added later without
  infrared keep the file (2026-12-22): the lines of a frame that has none are 65535, nothing in the light. The Dust window then
  reads it as it reads the file of a Toggle pass. Not
  for a preview of frames, ultra or half resolution. A strip opened by a preview made before the setting was
  switched on has no infrared white lines: its frames are scanned without infrared.
- **The crossings of a 135i** (found while this was tried on the model): `framescan.crossing_pass` plans its passes
  at 300 dpi at exposure 1, at which a 135i's holder cannot keep up, so any frame that needed a crossing was
  refused. `Driver135i._fitted` gives them the exposure of the preview (1.5).
- **Along** (2026-12-22): `infrared.along_shift` finds the holder's bars in the green of the colour as the scanner sent it,
  where green stands 12 lines after the picture's lines at 3600 (`frames.shift`). It is told so now (`green=12`); before, the
  infrared picture was laid 12 lines late.
- **By the dust** (2026-12-24, on alfonscarpio's scan, issue 5; not run on a scanner): a panorama holder has no bars between
  its frames, and `along_shift` left the infrared of four frames 126, 140, 118 and 103 lines of 3600 late (the colour read
  backward, the infrared forward). `infrared.dust_place` finds the place by the specks both show, each measured against how
  uneven the film is around it; the match must beat the best one elsewhere 2.5 times (2.8 to 60 on eight real frames of
  a 135i and an 8200i), and at least five separate places of the film must bear it out (28 and more on those frames). The first
  alone is not enough: with the infrared of another frame, looked for within 40 lines only, it was reached (2.96), and one
  speck beside one dark spot of the picture has no rival at all. Of such matches one in 208 passed both (2.52, 6.4 places: another frame's infrared, looked for
  within 40 lines), the others had 3.8 places at the most. The film drifts by up to 17 lines within a frame, so the lines follow a straight line, and from there the dust itself, measured every 200 lines on 400 (`_followed`): the holder
  moves unevenly, 4 to 7 lines to and fro within a frame of 3600 (tsaijack, issue 28). On seven real frames what was left along
  the film became less or stayed. `joins.infrared_place` asks it first, then again near the other frames' place, then the
  bars and edges (`infrared_along`, `infrared_across`); a frame the bars put more than 40 lines from its neighbours goes
  where they lie, of those whose infrared pass ran the same way against their first colour pass (`infrared_ways`: after one
  or three exposures it runs the other way and lies about 104 lines late, after two it does not). `infrared.json` says `"by": "dust"`.
  Marks with a speck under them went from 9-42 % to 90-100 %.
- **An infrared pass read too slowly** (sipkewoudstra, issue 37, 2026-12-24): the computer took the lines of the first of six backward
  infrared passes 2.4 s late, the holder turned back halfway in it, and the five passes after it each read the frame beyond their
  own. The bars look alike at every frame, so `along_shift` saw nothing. `joins.infrared_slipped` (2026-12-26, not run on a
  scanner) holds the part of a frame that does not lie by its own dust against the two frames beside it, up to 1000 lines off,
  and gives it to the one whose dust it shows at 12 places or more; a part that then shows nobody's dust is removed, and the scan
  says which frames to scan again. On eight real frames of alfonscarpio their own infrared had 31 to 224 places, that of another
  frame no sure match at all. The slip made anew from four of them: 39 to 86 % of the marked area was false before, 1 to 3 % after,
  also with the parts 300 and 600 lines off. A run with too little dust in every frame still tells nothing. A slow pass
  forward kept its place (tsaijack, issue 26, one scan).
  - **What held the reads up** (measured 2026-12-27 on the model of a 135i that gives its lines at 8.4 MB/s in real time, the editor's
    Station over it, an M4 Pro with other work on it; two frames and their infrared): between two reads the thread that reads
    widens the lines (0.5 ms), writes and flushes them (0.1), draws them for the page (0.2), looks at the Eject button (0.3 at
    the most) and writes two lines into the log of the transfers (0.02): 1 ms of the 59 a read has. But now and then a write takes
    0.1 to 0.75 s, whatever its size, the log's 90 bytes as well as the 1 MB of lines: 14 gaps of up to 0.31 s in one pass with
    nothing else done on purpose, up to 1.16 s with another program writing without a pause. That is the picture of pass 13 above; that
    it was the cause there is a conclusion, not a measurement. Crops asked for by the page without a pause held nothing up.
  - **The lines are written behind the reading** (2026-12-27, `optiscan/behind.py`; run on models only, on no scanner): one more
    thread writes the files, counts, tells the page, and writes the log's lines of the pass. The reading waits 20 ms at the most
    for it, and not at all while it is behind. The longest gap with the same measurements: 26 ms with another program writing (1157
    before), 84 ms with every tenth write 0.5 s late (680 before). One gap of 0.37 s was left in another run, by the times of
    the log's lines at the first read of a pass: up to there the log is written as before.
    What is sent, its order and the looks at Stop and at the Eject button between the reads are the same. At the last lines of a
    pass all is waited for, so a disk that fills ends the pass it filled in; the next pass begins once they are written. With 128 MB
    waiting (7 s of an infrared pass, whose lines are kept twice as wide) the reading waits, and the scanner with it, as before.
    It does not help against work in the program that keeps Python to itself (0.15 s in a test made for it).
    The 135 goes the same way, also a whole pass by command (`scan`, `session`, `prescan`). The commands with a sink of their own
    (`_run_to_files` in `optiscan/__main__.py`), `of135i.py`, and the 8200i and 8300i write between the reads as before.
- **The first frame after a turn swings aside** on one owner's 135i (tsaijack, issue 26, 2026-12-24): scanned backward right after the
  preview the window's edges lie 42 to 50 pixels aside from line 700 to 2700 of the pass, both alike, are back by 3300, and
  the far bar is turned by half a degree; seen on ten strips, not when that frame is scanned forward. On schabert68's scanner the
  same run of six frames shows nothing of it (the edges stay within about 4 pixels over all of frame 6, one run). The infrared
  follows such a swing where there is dust enough; the picture is left as it is. Tried only with that swing put into real
  frames by hand: right on five of seven, on two with little dust the infrared stays on the straight line.
  - **The USB log of it** (tsaijack, 0.2.1, 2026-12-24; `journal/2026-12-24/135i-tsaijack-frame-6-log.md`): the pass that swung
    (frame 6 backward, 6084 lines, period 65792) had the registers and motor tables of its neighbours but for what follows
    from the exposure, and the forward pass of the same frame that did not swing had the same motor tables. It ran in
    its nominal time (106.8 s of 107.2), with some 5 MB at the most waiting in the scanner: the computer's pauses are not the
    cause. The log has no picture lines, so the swing itself is not seen in it.
  - schabert68's six frames, which show nothing, were at exposure 1 (period 14000, 20 s a frame), these at 4.7: the
    holder went nearly five times slower. So it is not known yet whether the two scanners differ or the two speeds.
  - tsaijack's order for the last frame (back over it at 300 dpi, colour forward, back, infrared forward, back to the frame
    before; three crossings of about 3 s) took the swing away on three strips of theirs. Not in this code.
- **A scratch along the whole film** holds back 8 to 10 % of the infrared, and the clear level taken per column took half of
  that for the column's own: `_unscratched` gives such columns the level of their neighbours.
- **The exposure of the preview stays 1.5** (reckoned 2026-12-19 at the author's word from what there is): 1.5 is
  the shortest at which the motor keeps up with a line of 300 dpi (22.5 s for the holder, the 135's line of 5.6 ms
  and its step periods). With our gain codes (white at half of full scale at exposure 1) open light then reads
  0.75 of full scale, so nothing clips, the holes and gaps included, and the plan of exposures made from the preview
  holds. On the owner's frame the film reaches 0.52 of white in red, 0.23 in green and 0.14 in blue at the 99th
  percentile (VueScan's pass at 1200, exposure 1): 0.39, 0.17 and 0.11 of full scale in the preview. Exposure 2
  would put open light at full scale and take 30 s for nothing the plan needs.
- **The command line** (written 2026-12-19): `python -m optiscan infrared [--dpi 400..3600] [--out DIR]`
  (`of135i.infrared_pass`), with the holder loaded: the preview to the far end, one pass back over the whole
  holder by the infrared light at `--dpi` along (default 1800), the chip brings the holder home. In the directory:
  `preview/`, `infrared/frame-1.raw` (the pass as it came), `logs/`, and `infrared.raw` with `infrared.json` (one
  value a pixel, 5184 across, lines from the home end on at the pass's dpi). Behind the steps `preview` and
  `frames` as the editor's. 0 done, 5 stopped, 7 nothing sent.
- **Across** (written 2026-12-19; by the edges of the holder's window at the author's word, since the holder is in
  every picture): `infrared.across_shifts` finds, per 400 lines with film, where the window begins and ends across
  in the infrared and in the red of the colour (the place half way between holder and film, to a part of a pixel)
  and takes the middle block; `infrared.moved_across` moves every pixel by the straight line through the two
  edges' shifts. The editor does it per frame before `infrared.raw` is written and keeps what it found in
  `infrared.json` (`joins.infrared_across`); no edges in the stretch, nothing moved. On the Toggle frame every
  block agrees: the colour's edge 0.5 pixels before the infrared's at pixel 980 and 1.4 after it at 4394 (red;
  green and blue the same to 0.3), so the infrared picture is 0.06 % the smaller across, which is what the vendor's
  resizing by the flash's factors is for; after the move the edges lie within 0.03. The earlier reading of a step
  of 1.5 pixels at the middle came from a few specks: of 759 infrared places 7 show in the colour, too few to tell
  a step from a slope. The edge is the holder's, not the film's: dust lying on the film may still be a part of a
  pixel off, and the marks stay 3 pixels wider than the place. The Toggle scan's own `infrared.raw` is
  moved the same way when it is written (`write_toggle`, `infrared.lay_across`, 2026-12-20; the shifts in
  `infrared.json`); a scan stored before that is as it was.
- **Reg 0x101 with the lamp off** (written 2026-12-19): on no recording of a 135i. A 135 reads the lamp bit clear
  then (d0 after every pass). In an infrared pass `FramePasses.expect` takes the status with the lamp bit clear or
  set, so neither answer stops the run, and the pass's result keeps what was read (`status_lamp_off`); every other
  bit is checked as in any pass.
- **Not written**: an infrared pass at 7200; the driver also takes 400 to 1200 along (`framescan.INFRARED_DPIS`),
  which the editor does not offer.
- **Not known** (a scanner's to answer): which of the two reg 0x101 reads; the level of the infrared white lines
  at our gain codes on another scanner; whether the infrared pass back lies on the colour as the 135's passes do.

#### Everything on an owner's 135i (2026-12-21, Scanner Tester 0.8.0) **[hw]**

The first owner ran every step (`local/owners/135i-schabert68/run5`; small copies of the scans, one pixel and one line in 12).
Ran for the first time on a real 135i, each to its end: the scan with infrared (Toggle; 72398 lines, 291 s), the preview to the far
end and the way home (46.6 s), frames backward and forward with crossings and two exposures (151 s), a frame and an infrared pass
of its own at 1800 (80.8 s), a stop in a whole scan and in a preview, three starts, loads and quits in a row without the power
switch, `out`. Reg 0x101 with the lamp off reads d0: the lamp bit is clear, as on the 135.

What it showed, and what was written for it the same day (on made-up scanners only, never run):

- **The rollers do not always take the holder**: 4 loads of 18. Reg 0x101 reads d9 to the end of the way in and f8 after it; in a
  good load the home sensor goes out after 0.65 s (d1). The holder has not moved. The motor stop leaves 031=f7 032=1d 100=f0 101=d8
  002=08 033=8e: the stage "not taken in". From there `load` selects the loader's sensor again (`load.LoaderSensor135i`), waits for
  the holder and makes the warm load (`Load135i(again=True)`); before, the scanner had to be switched off. The two loads of
  "Two loads that failed" on the 135 read the same (d9, f9, f8).
- **A holder still being pushed** when the load reads the state (032=1b 100=70 101=f0; two loads refused) is waited for, 5 s at most.
- **Taken out after the start** (031=ff 032=1b 100=70 101=f0, "started, holder out"): the load waits for it.
- **Taken out of a closed scanner and put back**: reg 0x101 = d8, reg 0x32 = 07. **Closed after a stopped scan**: 101=e8. Both have the
  standby bit of reg 0x31 low (77), which tells them from an open session, and are started as from f8.
- **After the eject** that follows a scan (031=f7 032=9f 101=f8, "ejected"): the quit without a move closes the session
  (`Quit135i(ejected=True)`), and the start goes on from there. In the editor Connect makes both. Since 2026-12-22 a build with the
  step `reload` loads the next holder from there at once, as the vendor's program does ("The load after a scan and its eject").
- **`out`** brought the holder out and stopped only because reg 0x32 read 1f after the move: bits 3 and 4 are set once the motor has
  run. The scanner then reads "started, holder", and the load that followed went through. With the check corrected `out` has not run.

**Where the pictures of a strip lie: one rule for both models** (`framescan.ahead_of`). The three passes of the 135i lay 118 lines
before, 2 and 102 lines after the lines they were sent over, where the 135 has a steady 230; the plan sent all of them 230 early, and
frame 2 lost 107 lines at its edge backward and 207 forward. Two things explain it: a crossing at 300 dpi gets 115 lines ahead of its
count while the motor comes up to speed (`scan.ramp_lag` gives 100 for it, with the other sign) and stays ahead, and a turn takes up
104 lines before the holder follows (75 to 93 were measured between passes there and back). With 126 lines after the preview this
gives 115, 0 and -104 for the 135i, and for the runs of the 135 of 2026-12-13 230 backward after the preview (227 measured) and 241
forward after a crossing (242 measured). `from_where` now plans each frame's stretch by its own passes, on both models; passes back
and forth over a frame take 104 lines more so that both have it whole. Not changed, for want of a measurement: runs that begin at the
home sensor without a preview, the passes at 7200 (`ultra_weave`) and the preview of the frames (`preview_weave`). Not run on either
scanner; the 135i's figures are from one run, read off copies of 12 lines a step. Its preview lies 87 to 135 lines before a whole
pass at 3600 (the 135: 97). The infrared pass forward lay 92 lines after its colour frame backward.

**Every pass of a frame forward** (`from_where(..., forward=True)`, written 2026-12-25, not run on a scanner as a run). The holder
comes back to the start of the frames by a crossing before every exposure and before the infrared. Each crossing takes it 115 lines
further than is counted, and with no backward pass between them that would add up to 345 lines at the fourth pass. So every crossing
after the first pass of a frame is sent 120 lines shorter (`CROSSING_SHORT`; a 135i went from 118 to -2 over one), and by the
reckoning all passes of a frame lie within 25 lines. `forward_fits` refuses a plan by the same reckoning. What ran of it: a crossing
back and frames forward after it, on both models; two such crossings in one run with frames forward after each have not.

**The exposure a 135i's preview advises** (2026-12-21, read off the owner's run; not run on a scanner). The preview at
exposure 1.5 and the frames at 1 and 2 read the same levels of the same film (thinnest place of red 37800, 37800, 38700):
the shading table brings each pass to one level whatever its exposure, so the preview's exposure does not matter. But
`meter.channel_limits` took that level to be the 135's (`scan.FLAT[1]`), where a 135i's is 22 to 25 % lower
(`scan.flat`): its strip got 4.8 for red where 3.9 keeps the thinnest place below `HEADROOM`. The preview's `pass.json`
now has its `table_level`, which `app/scanner.py` plan hands on. The 135i's own exposure limits are still the 135's
(the pixel's well, `WELL`); the frame at exposures 1, 2 and 4 of Scanner Tester 0.9.0 shows where red runs full.

**The light and the line of a 135i in the editor** (2026-12-22, read off the same run): a line at exposure 1 takes 3.735 ms
(5364 lines at exposure 2 in 40.07 s, 5388 at 1 in 20.13 s; `models.Profile.seconds_per_line`), the film lies between pixels
976 to 984 and 4401 to 4440 of a line on two units (`across`), and at about 870 to 4297 on a third (its owner's measure,
2026-12-23): the place is looked for in every pass (`frames.film_place`). The passes of `framescan` bring open light to half of full scale at every
exposure and the shading table to 81920, 83968, 87552 (`scan.flat`), so that film's base in red is at 0.23 of the converter at
exposure 1, 0.46 at 2, 0.90 at 3.9 and over it at 5 (`picture/fill.py`, `scale_of`; by the 135's numbers it was shown as 0.72 at
3.9). Open light in its own white line is about 22300, 30700, 27900 on the measure of `meter.OPEN_UNIT`. How full a pixel can get
nobody has measured on a 135i: the exposures are planned with the 135's number, and the editor names it as not measured.

#### Pins that differ from one 135i to another (2026-12-21)

#### The second run of our driver on that 135i (2026-12-22, Scanner Tester 0.10.0) **[hw]**

schabert68 (issue 3) ran every round, 117 commands; each that was sent came to its end, and two were refused before a write because the
scanner stood elsewhere. For the first time on a real 135i:

- **Without the switch**: a second whole scan with the holder inside (`again`), also after a stopped scan, twice; a second preview;
  the next strip straight after an eject (`reload`); `out` with the holder in the slot at switching on, and with it left deep inside
  after a load, where one move was enough.
- **29 loads of 29** took the holder at the first try (4 of 18 failed the day before). The second try of a load was not needed, so that
  repair has still not been seen at work. A start with a holder in the slot moves it out in 1.598 s, a quit in 0.88 s.
- **Six frames in a row**, back from the far end: 166.7 s, 35298 lines. All six whole, 0 to 24 lines from where the preview has
  them. **Two frames** and **one three times** (exposure 1 back, 2 forth, 4 back): whole too. A frame after a crossing at 300 dpi lies
  96 to 108 lines earlier than its motor place: the shift `framescan.ahead_of` plans with.
- **7200**: 72441 lines of 72441 in 565.7 s. Even and odd columns see a place 4 lines apart in all three colours (correlation 0.28 to 0.61
  against 0.14 to 0.22 unshifted), as on the 135; the colour rows lie 24 lines apart; even and odd columns differ by 0.2 to 0.6 % in level.
- **Repeated scans** at 1200 lie within 0 to 3 lines of 3600 on each other and differ by up to 1.4 % in level; two previews by 9 lines.
- **Exposure**: the level of a frame is the same at 1, 2 and 4 (the shading table brings every pass to one level); the lightest half per
  cent of the frame reads 28055, 28511, 29281 in red, so red does not run full at 4 on that film. The local noise in the
  flattest places, film grain included, in percent of the level (every twelfth pixel, one frame):

  | Level | red 1 / 2 / 4 | green | blue |
  |---|---|---|---|
  | 2000 to 4000 | 5.4 / 3.9 / 3.1 | 5.9 / 4.4 / 3.6 | 5.9 / 4.5 / 3.7 |
  | 8000 to 16000 | 3.9 / 3.1 / 2.7 | 4.5 / 3.8 / 3.7 | 3.7 / 3.0 / 2.6 |

  So exposure 2 takes most of what there is to take in the light parts, 4 still helps in the dense ones.

Not seen yet: a load that is asked for again after the rollers missed, the app itself on a 135i, and any of this on a second unit.

A third owner's 135i (Apple silicon Mac, QuickScan Plus 2.8.8.1, Scanner Tester 0.5.0; `recordings/135i-jlwilliamsomaha`,
the analysis in `journal/2026-12-21/135i-jlwilliamsomaha.md`) reads two registers otherwise than the first owner's:

| Reading | First unit | Second unit | Third unit |
|---|---|---|---|
| reg 0x37 at power-on | 15 | 15 | 14 (bit 0 never set; 34, 74, b4 later) |
| reg 0x31, no holder | ff / 7f | fe | fe / 7e |
| reg 0x31, holder in | f7 / 77 | f7 | fe / 7e (bit 3 never low, 1061 reads) |
| reg 0x101, first read after power-on | 40 | 40 | d0 |
| the Eject button, interrupt byte | 44 | | 48 |
| the third film button | 04 | | 28 |
| a holder pushed in | 08 | 08 | no byte (eleven pushes) |

The vendor's program writes these registers back as it read them (reg 0x31 with only the standby bit changed: fe and 7e
on the third unit), so its sequences are the same on all three. Ours now are too: `sequence.UNIT_PINS` names reg 0x37
bit 0 and reg 0x31 bits 0 and 3, the 135i's checks (`start.start_kind_135i`, `ColdStart135i`, `BringOut135i`,
`load.Load135i`, `quit.Quit135i`, `calibrate.FrontEnd`, `of135i.stage`) take them either way, and `Sequence.set_bit`
writes what was read. Bit 3 of reg 0x31 therefore no longer tells a holder from none; the status (reg 0x101) and reg 0x32
still do. With the readings taken so, the third unit's start (no holder, and with the holder at the slot), load, scan
at 3600 and 1200, scan with infrared (Toggle), stop in a pass and quit are the recorded ones
(`tests/test_135i_units.py` replays the starts, the loads and the quits; the scans were replayed in scratch, with
the program's polls and its one extra red gain write after the white lines left out; the modes top, ladder, bw and
slides are not ours and part where the owner's settings do).

A holder pushed in sends no interrupt byte on that unit. The program there clears bit 6 of reg 0x35 (`0x35 = bb`,
`CAsic::LoaderEjectSel`) and reads regs 0x35 and 0x32 every 0.9 s: bit 6 of reg 0x32 then reads 1 with no holder at the
slot and 0 with one, and it loads 0.5 s after the change. Ours does not write reg 0x35: where its start left no holder
at the slot (stages "started" and "started, holder in") the load's wait takes reg 0x101 with the loader bit as the push
(`load.wait_for_insert(found=holder_at_slot)`), reads only. Its settings keys (`LoaderEjectSwitch`, `LoaderReadyReg`) are not in
our copy of the 135i's plist (2.8.8.2): his file most likely differs; not seen.

Starts from more warm states (2026-12-21, from the same recordings). Reg 0x101 = f0 or e0 (the holder taken out after
it came out; seven starts on the third unit, many on the second unit's Windows recordings, one refused on the first
unit by our tester) is a warm start with no holder: the program writes what it writes from d0, and reg 0x32 reads 1b
and 1d there for 03 and 05 (bits 3 and 4, `sequence.REG32_135I_KEPT`, set until the power goes; 1f for 07 when the
holder is pushed in). Bit 6 of reg 0x37 stays set after scans as bits 5 and 7 do (74 on the third unit, 75 on the
second): `start.REG37_135I_KEPT = e0`. Where a scan had been stopped before the program was closed (two starts), the
home sensor does not see the carriage after reg 0x32 bit 1 is cleared (reg 0x101 = d0 for d8): the program reads reg
0x100 twice and moves home, the start-up move's writes and tables with reg 0x02 = 1c (backwards), no reg 0x09 around
it and a feed of 71490 steps that the home sensor ends (0.23 s, reg 0x101 d9 then d8); the rest is as without it,
reg 0x32 reading 03 and 05 (the move clears the kept bits). Reg 0x02 stays 1c, and the load that follows writes the
way in as the long line it writes after the start-up move (`load.Load135i(moved=True)`, chosen by reg 0x02 in
`of135i.Run.load`). `ColdStart135i._home_move`; all eleven starts and the eight loads of the third unit are replayed.

The quit and the load from the other stages (2026-12-21, after GitHub issue 23, found by reading the code and on a
made-up scanner). `quit.Quit135i` took reg 0x32 as 03 or 05 only, so it stopped after its lamp-off and standby writes where
the start or a warm load had kept bits 3 and 4 (1b, 1d), and `eject` was refused there before any write. The program writes back what
it reads: the third unit's quit with no holder reads 43 and 45 and writes 41 and 47 ("open"). Both take the kept bits
now. A quit from 1b, or from 1d with reg 0x101 = d8, is still on no recording. **[not run on a scanner]**
A quit after a start that left the holder at the slot, nothing loaded, is on two recordings ("irpreview" of the third
unit, "panorama" of the first unit's second run): the quit of a loaded holder with reg 0x32 = 1f, 1d and reg 0x101 =
f8. It is `Quit135i(at_slot=True)`, the quit from stage "started, holder"; before, that stage had none.
The load from "started, holder" waited for the byte 08 alone, which the third unit never sends. In its two recordings the
holder was taken out and pushed in again, and the program saw reg 0x32 go 1f, 5b, 1f. Bit 6 shows only after its write
`0x35 = bb` (669 reads; without the write the first unit reads 1b), so ours reads reg 0x101 instead: f8, f0 with the holder
out, f8 (`load.HolderPutBack`; the pairs 1b with f0 and 1f with f8 are in our own logs of the first unit).
**[not run on a scanner]**

A start with a holder at the slot of a scanner just switched on (reg 0x101 = 48) goes by the step `out` first; in the editor
Connect makes it where `out` is allowed and refuses otherwise. Refused on any 135i before any write: reg 0x101 values on no
recording. The vendor's own load fails on the third unit when nobody pushes the holder (f8 after the way in, then a 3090-step move out), as
ours did twice on the first unit.

#### Trials by owners, written 2026-12-19

- **Scanner Tester 0.6.0** (`tools/tester/drive.py`, program "OptiScan's own driver (trial)", a 135i on a Mac):
  the commands of `optiscan/of135i.py` one at a time, each on the owner's press: read the state; start, load,
  quit; scan at 1200; scan at 3600 and eject; scan with infrared. The gate is opened for the one step of the
  command and closed again. A command sends nothing unless the stage read is one it starts from
  (`of135i.STARTS_FROM`). The file to send holds each command's log (`optiscan/runlog.py`), its `<step>.json`,
  the calibration lines and a copy of the scan with every twelfth line and pixel; the scans stay on the owner's
  disk.
- **Scanner Tester 0.8.0** (written 2026-12-21, run only on the model of the scanner): what was still not known. The
  start, the load and the quit three times without switching off, and two strips in a row at 1200: a start from reg
  0x101 = f8 as our own quit leaves it, and the warm load after it, have not run on a scanner. The quit after a start with
  the holder at the slot. The editor's own passes as one command each (`optiscan/strip135i.py`): the preview at 300 dpi
  to the far end and home; frame 5 at exposure 2 and frame 2 at 1 and 2 on the way back; a frame in colour and by the
  infrared light alone at 1800; the preview stopped after a quarter. They leave the scanner as a whole pass does, so the
  quit follows. The first owner ran them all on 2026-12-21 ("Everything on an owner's 135i").
- **After an eject** a real unit read regs 0x31 = f7, 0x32 = 9f, 0x101 = f8 (schabert68, 2026-12-20). The quit without a move
  and a new start go on from there, or the load `reload` ("The load after a scan and its eject"). Two recordings of the buttons
  (schabert68 2026-12-17 at 87.5 s, jlwilliamsomaha at 54.0 s) have another load after an eject, with the lamp on and a whole
  register table before the way in (reg 0x32 1f to 1d, 0x03 = 30, 0x101 dd, d5, f5, f4, then d5, dd, dc): both in a session
  with no scan. That form is not written.
- **The next Scanner Tester** (written 2026-12-22, not released, run only on made-up scanners): the holder in the slot at power-on
  (`out`), two scans and two previews with the holder left inside, a scan after a stopped one (`again`), the next strip
  straight after an eject (`reload`), a holder left inside on purpose, 7200 (`ultra`). The steps and what each is to answer:
  `docs/plan.md`, item 3.
- **Trial build of the app** (`TRIAL=<steps> zsh packaging/macos/build.sh`, into `local/appbuild/dist-trial`
  or `dist-x86_64-trial`): the steps are in `trial.txt` inside the application and
  `packaging/optiscan_app.py` puts them into `OPTISCAN_TRIAL` at the start. In it the editor drives a 135i
  through `optiscan/driver135i.py` (Connect, the holder in, Preview to the far end, frames on the way back).

Not written: the load with the lamp on; a pass again with no new calibration; a load after a scan at 7200 and its eject; the
scan with infrared below 3600; the vendor's own separate infrared pass (`NegativeIR`, on no recording); 7200 and passes over
the whole holder in the editor.

No open project drives a 135i (searched 2026-12-19: SANE lists neither it nor its chip; VueScan is closed), so the
owners' recordings and the vendor's driver stay the only sources.

## Cold start, step by step

`optiscan/start.py` is the vendor's start as code; `tests/test_start.py` runs it
against four recordings of the vendor application (three with a holder, one
without) with the recording standing in for the scanner. Every transfer the
code makes is the next one in the recording, reads included, and every pause of
the vendor's is there within 4 ms. Left out are the SPI flash requests and the
interrupt endpoint. Not run on the scanner. **[trace]**

Before its first transfer the vendor calls `USBDeviceOpen`, `SetConfiguration 1`,
`USBInterfaceOpen`, waits 100 ms and calls `USBDeviceClose`.

| Step | Transfers | Pause after |
|---|---|---|
| look | read GPIO (00), read 0x03 twice (8f) | |
| registers, first pass | `0e = 00`, base table, 0x114/0x115, `0x8c` twice, 0x0b/0x13/0x0b; flash identification | 100 ms |
| front end | `0a = 48`, eight front-end writes | 53 ms |
| status | read 0x101: d8 with a holder, d0 without | 100 ms |
| registers, second pass | base table, 0x114/0x115, `0x8c` twice, 0x0b/0x13/0x0b; flash identification, six flash blocks read | (13 ms of flash reads) |
| lamp, front end | read 0x101 twice, `03 = 00`, eight front-end writes, read `0x8e` index 0 (00) | |
| standby | read 0x31, write it with bit 7 clear; read, write with bit 7 set | 11 ms in between |
| home sensor | read 0x32, write with bit 1 clear; read 0x101 (d8 in every recording) | |
| lights | `36 = fc`, `33 = 8e` | |
| loader sensor | read 0x32, write with bit 1 set; read 0x101: bit 3 = holder at the slot | |
| start-up move, only with a holder | `09 = 08`; `02 = 18, ae = 00, af = ff`, FEEDL = 6690; table to 0x1000c000 and 0x10010000; `0f = 01`; read 0x101 until the motor bit clears (1.67 s) | 11 ms |
| | `09 = 00` | |
| interrupt select | read 0x32, write with bit 0 set (already set) | |
| idle | read 0x03 (00); after a move `02 = 58`, FEEDL = 1, LPERIOD = 30000, `1c = 00`, 0x8a to 0x92 = 00 | |
| | `0x8c` twice, 0x0b/0x13/0x0b, read `0x8e` index 0, read 0x101, `03 = 00` | |
| standby | read 0x31, write with bit 7 set (already set); flash identification | |

The bits are the ones the vendor config names (see "Status registers"): the
driver functions that use them are `CAsic::HolderHomeSensorSel`,
`HolderInterruptSel` and `IsLoaderOnHomeSensor`, which read the register and
mask from `LoaderHomeSensorReg`, `LoaderInterruptReg` and `LoaderSensorReg`.
Bit 1 of reg 0x32 chooses what bit 3 of reg 0x101 reports: with it clear the
bit is set whether or not a holder is in (the home sensor of the transport, by
the config name), with it set the bit follows the holder at the slot. Bit 2 of
0x32 reads the same way (9d with bit 1 clear; 9f or 9b with it set). The 11 ms
after the move is the config's `StopTime = 10`.

Reads of 0x31 and 0x32 differ with the holder: f7 and 9f with one, ff and 9b
without. `start.py` stops at the first reply that is not in the recordings and
writes nothing more, except `0f = 00`, `02 = 48` if the motor bit is set (that
stop is not verified on the scanner).

The byte 0x08 on the interrupt endpoint (pipe 3) is read by a second thread of
the driver (`CScan::InterruptEventDetectThread`), not by the start sequence. In
the three recordings with a holder it arrives 7 to 10 ms after the first status
read; without a holder it does not arrive.

### On the scanner, no holder (2026-12-07)

`python -m optiscan start`, scanner just switched on, holder out
(gpio 00, 0x01 = 00, 0x03 = 8f, 0x101 = 40). **[hw]**

- The sequence ran to its end: every reply was one the recordings have. Reg
  0x101 read d0 after the first pass, d8 with bit 1 of 0x32 clear, d0 again.
- No move was started, as in the vendor's start without a holder.
- After: gpio 00, 0x01 = 22, 0x02 = 78, 0x03 = 00, 0x09 = 00, 0x31 = ff,
  0x32 = 9b, 0x100 = 70, 0x101 = d0, steady over 3 s (123 reads). These are the
  values the vendor application leaves in the same case.

The holder was then pushed in with the scanner left as it was and no
application running: gpio 01, 0x31 = f7, 0x32 = 9f, 0x100 = f0, 0x101 = d8,
steady, motor bit clear; 0x01, 0x02, 0x03 unchanged (22, 78, 00). Nothing was
written in that state. The GPIO read was 00 without the holder and 01 with it.

### On the scanner, with a holder (2026-12-07)

Same command, scanner switched off and on with the holder in (gpio 00,
0x01 = 00, 0x02 = 00, 0x03 = 8f, 0x31 = ff, 0x32 = 86, 0x101 = 48). **[hw]**

- The sequence ran to its end, every reply as in the recordings.
- The start-up move took 1.666 s (1.667 s in the vendor traces). Reg 0x101
  went d8, d9, f9, f8 and back to d8. The owner watched: it looked normal.
- After: gpio 01, 0x01 = 22, 0x02 = 58, 0x03 = 00, 0x09 = 00, 0x31 = f7,
  0x32 = 9f, FEEDL = 1, 0x100 = f0, 0x101 = d8, steady over 3 s (122 reads):
  the values the vendor application has after its own start.

This is the first motor start (`0x0f = 01`) sent by this code.

### On the scanner, holder left loaded (2026-12-07)

Scanner switched off and on with the holder still at the depth the load of the
night before left it. Power-on state: gpio **01**, 0x01 = 00, 0x02 = 00,
0x03 = 8f, 0x31 = ff, 0x32 = 86, 0x100 = f0, 0x101 = 48; the owner had touched
nothing and saw the eject button lit yellow. `start` was changed to accept
gpio 01 with these registers and run. **[hw]**

- The sequence ran to its end, every reply as in the recordings; the start-up
  move took 1.666 s, reg 0x101 d8, d9, f9, f8, d8.
- The owner watched: the holder came out. So the BACKSCAN move runs outwards,
  and from the loaded depth it brings the holder back to the slot.
- After: 0x01 = 22, 0x02 = 58, 0x03 = 00, 0x09 = 00, 0x31 = f7, 0x32 = 9f,
  0x101 = d8.
- One byte was waiting on the interrupt endpoint afterwards: **44**, not the 08
  of a start with the holder at the slot. 0x44 is the fifth value of the
  config's `ButtonID = 8,32,64,4,68`.

The start-up move is made in `CScanApi::Register` itself **[mac]**: BACKSCAN
on, `CAsic::MoveCarriage` by one inch, BACKSCAN off, with the loader sensor as
the only condition. `Unregister` (quit) and the eject button make the same
move by half an inch (see "Interrupt bytes and the eject"). An earlier version
of these notes named `CAsic::HolderHomeCarriage` for it; that function is
called too, but takes its distance from config keys this model does not have.

### Interrupt bytes and the eject

`CScan::WaitInterruptEvent` reads one byte from the interrupt endpoint every
50 ms and compares it with each value of `ButtonID = 8,32,64,4,68`; the entry
of `ButtonIDMask = 0x20,0x10,0x10,0x10,0x100` at the same place says what to
do. Bytes that come during a scan are dropped. **[mac]**

| Byte | Mask | What the driver does |
|---|---|---|
| 08 | 0x20 | holder pushed in: the load ("Holder load") |
| 20, 40, 04 | 0x10 | nothing in the scanner; the application is told button 2, 3 or 4 (Positive, Negative, Custom; which is which is the application's business) |
| 44 | 0x100 | eject |

One 135i (the third owner's) gives 48 for Eject and 28 for Custom, and no byte for a holder pushed in ("Pins that differ from
one 135i to another"); `driver.BUTTONS` and `driver.EJECT_BYTES` have both. An 8200i has two buttons of its own, 40 and 08 (its
section below).

The eject, as the driver has it (not recorded, not sent by this project):
wait 500 ms; only if a load was made in this session: home sensor selected
(reg 0x32 bit 1 low); if the home sensor bit of reg 0x101 is clear, the second
load move again (back to the sensor); holder light off; reg 0x32 bit 1 high;
if the loader sensor bit is set: BACKSCAN on, half an inch out (`02 = 18`,
3090 steps), BACKSCAN off. Nothing is initialised again afterwards: the
driver goes on waiting for byte 08 and loads the next holder the same way.
The quit of "Quit after a scan" ends with the same move.

Seen a second time 2026-12-07 evening, again after a power-on with the
holder left loaded and the start-up move: 44, where a start with the holder
at the slot leaves 08.

So byte 44 is the eject button. Why one waited after the power-on with the
holder left inside (above) is not explained by the driver.

Limits in the vendor's load: after each move it waits up to 1.5 s for the
motor bit to clear and then goes on whatever the result; it sends no stop.
If the loader sensor bit is still set after the first move, it pushes the
holder back out instead of making the second.

### Frames in one go forward (written 2026-12-10, run on the scanner that evening)

The editor's preview frame by frame and its scan of frames used to make, for
every pass, a fast move from the home sensor to the frame, the pass, and the
chip's return home. With six frames that is six trips there and back, and the
three passes of a frame with OptiScan three more each. The author asked for
fewer moves back and forth.

`framescan.chain_sweeps` (the editor uses it for both): frames next to each
other (their numbers follow) go in one run. One fast move to the first of
them; its pass without AGOHOME (`02 = 10`, "stay"); the next frame's pass
starts where that one stopped, with only `003=30` written first and the
shading table of its exposure ("here"); and so on; the last pass of the run
has AGOHOME and the chip brings the holder home. The passes of a run cover
the strip without a gap: each ends half way between its frame and the next.
A frame left out ends the run: the next run begins with a fast move, and the
frame left out is not scanned. The second exposures of OptiScan go the same
way after the first ones, over the same lines as each frame's first pass,
frames next to each other in one run; then the third.

What ran on the scanner of this: passes without AGOHOME stop at once after the
last line and a pass can start from there, forward after backward and the
other way (`backtest --sweeps`, 2026-12-07); a forward pass that started
where a backward one stopped lay on a pass after a fast move to 1-2 lines. A
forward pass that starts where a forward one stopped has not run; nor has a
run at 300 dpi in half steps. Where the picture of such a pass begins is
reckoned as after a fast move (the ramp lag of `preview_start` at 300 dpi,
none at 3600); the preview's join finds it by the picture anyway.

The preview frame by frame stopped four times on 2026-12-10 with "no data
after 1 s" on the first pass over frame 3, after the fast move there from the
home sensor (13:21 with no exposure 12 in the job, so not the pass after a long
one). The cause is in "A shorter exposure after a longer one" below.

On the scanner, 2026-12-10 evening, from the editor, the film of the day
(exposures 3.3, 3.4, 3.3, 3.2, 3.3, 3.4):

- 19:57 and 20:08, the preview of all six frames in one run, before the fix
  below: frames 1 and 2 came in (916 lines; frame 2's pass started where
  frame 1's stopped, so a forward pass from where a forward one stopped
  works), frame 3's pass gave no data. After it `0x101` read `f8` once and
  `c5` once (motor bit set, as at 09:33).
- 20:31, with the fix: all six frames in one run, 83 s, `0x101 = f8` after
  it (`~/Pictures/OptiScan/20261210-203141`, the editor's
  scans folder). Against the preview before, the frames lie 0, -1,
  -3, -4, -6, -8 lines of 300 dpi off the arithmetic (`late_lines`): each
  pass from where the one before stopped starts about 1.5 lines early, which
  the editor puts right by the picture.
- 20:33, frames 2 and 3 at 3600 in one run (3.4, then 3.3): 3 min 49 s, both
  frames whole with their margins, the joint between the passes in the strip
  between the frames, nothing missing or doubled there.
- 20:37, frame 5 alone at 3600: laid over the scan of frames 2 and 3 (they
  stay, `"kept"`), 2 min 14 s. The editor names the frames 2, 3, 5 in every
  tab and after Auto crop, and the export writes `frame-5.tif`.

### A shorter exposure after a longer one

Every pass that gave no data on 2026-12-10 had a shorter exposure than the
pass before it in the same run: 3.3 after 3.4 (twice, frame 3 of a run), 3.2
after 12 (09:33), and the four stops on frame 3 (3.3 after 3.4). Every pass
that ran had the same exposure as the one before or a longer one (09:17:
3.3, 5.5, 12; `frametest` 2, 2, 4, 4, 6, 6, 12, 12; the scans frame by frame
at 3 for every frame). The calibration writes the vendor's line period
(`LPERIOD`, exposure 1) back after each block of dark lines; the passes left
their own period in the chip, so the first pass of a run always came up to
its period from the shortest one, and a later pass could come down to it.
`FramePasses` now writes the vendor's line period back, motor stopped, before
every pass but the first (`framescan.py`, then `PAUSE_SETTLE`). With it the
run of 20:31 above went through three such steps down (3.4 to 3.3, 3.3 to
3.2, 3.4 to 3.3 at 3600 too). What in the chip needs it is not known: a line
counter that a shorter period comes in above is a guess.

2026-12-10 21:22, frames 2 and 3 at 3600 with OptiScan from the editor
(`~/Pictures/OptiScan/20261210-212223`): three runs of two passes, 3.4 and
3.3, then 5.7 and 5.5, then 12 and 11.9, each run from a fast move and home by
the chip; 22 min 35 s from the start of the calibration to the last line. All
six passes gave their lines: three steps down within a run and two steps up
from the run before. The editor joined the three passes of each frame; its
noise against the first pass alone, red, green, blue: frame 2 0.75, 0.76,
0.73; frame 3 0.84, 0.88, 0.93.

### The start-up move again: an inch at a time (written 2026-12-10, run on the scanner that evening)

A pass that stops on its way (2026-12-10, three times: the pass after one at
exposure 12 in a frame preview, "no data after 1 s") leaves the holder at the
next frame, several inches in. The cold start's move brings it an inch out,
and until now the scanner had to be switched off and on for every further
inch: from the state the cold start leaves nothing of ours moved.

`start.OutMove` makes the start-up move again from that state: the same writes
as the move of the cold start (reg 0x09 = 08 to 09 = 00: 6690 steps outwards
with BACKSCAN, the same table), then the motor registers back to what the
cold start leaves, so that it can follow itself. Checked first: the state must
be the cold start's with a holder (`load.AFTER_START`); otherwise nothing is
written. The vendor makes this move once per power-on.

Reg 0x31 read b3 for f7 after a start while the Eject button was being pressed
(the editor's reads between presses, 12:24): bits 6 and 2, the same bits as
byte 44 of the button, are low while it is held. `start.after_start_problem`
lets those two bits through, and after each move `Driver.out_move` makes the
move again while reg 0x31 says the button is held (at most 12 moves). This
reading of reg 0x31 is an observation, not from the vendor's driver.

In the editor: Eject after a start (on the page or on the scanner) makes this
move; holding Eject on the scanner keeps it going. The loader sensor sees the
holder at the slot as well as inside, so the editor cannot tell when it is out:
the person stops.

On the scanner, 2026-12-10 evening, after a frame preview stopped with the
holder at frame 3: the cold start (`eject`, eighth steps, 1.316 s) and then
eight moves an inch each (1.316 s each) brought it out; every move left
`0x101 = d8`. The step select of the moves must be the one reg 0xa0 holds: a
one-off script of mine made ten moves with the module's default (half steps)
after `eject` had set eighth steps, so each went a quarter of an inch in
1.666 s. The commands and the editor set the module the same way every time
and check reg 0xa0 against it; nothing outside them should drive the moves.
Earlier that day four moves from the editor after a cold start left the
holder at the slot, too shallow for the next cold start (reg 0x32 read 9b),
and the author pulled it out by hand.

Eject in the editor before Connect did nothing (no handle was open); it now
opens the scanner first.

### The Eject button during a pass (written 2026-12-10; the page's button ran on the scanner)

The vendor driver drops every byte that comes during a scan. The editor does
not: while a pass delivers its lines, the driver looks at the interrupt
endpoint about every 0.3 s (`Driver._eject_pressed`: a read that waits 1 ms,
nothing written; only with `Driver.eject_button` set, which the editor does
and the commands do not). Byte 44 ends the pass the way a cancel ends it: the
end of the read is sent early, the chip brings the holder home, and the
editor then makes the quit move, so the holder comes out. Other bytes are
dropped. The Eject button of the page does the same while a pass runs.

It works only where a cancel does: while lines are coming. During the
calibration, a fast move or the chip's return the press is not seen. From a
state no sequence starts from (a pass that stopped with a fault) there is
still no move out: the scanner off and on, then Eject.

Checked on the model of the scanner only (`tests/test_driver.py`). Whether a
1 ms read of the interrupt endpoint between the bulk reads disturbs a pass,
and whether a held button sends byte 44 once or again and again, is not known.

On the scanner, 2026-12-10 20:42: a whole pass at 3600 and exposure 2, with
the interrupt read on; nothing pressed on the scanner for 106 s, the pass ran
on undisturbed (no byte came). Then the page's Eject: the pass stopped at once,
the chip brought the holder home and the quit move took it out (1 s); the
holder came out. The scanner's own button during a pass has not been pressed.

2026-12-10 21:11, a scan of frames 2 and 3 at 3600 with OptiScan: the pass of
frame 3 at 3.3 (the last of the first run, with AGOHOME) ended 27 s in the way
a cancel ends it, with no cancel from the page; reg 0x31 read b3 at that
moment, the reading of a held Eject. The program then failed
(`FramePasses._return` took no `cut`, and `away` was still set, so the status
of a holder back home would not have been accepted either; both fixed, with a
test on the model). The motor stop it sent left the holder in frame 3; the
cold start and six moves of an inch brought it out.

A cancel in a pass that stays (no AGOHOME: every pass of a run but the last)
used to send the motor stop and leave the holder where it was. Now
(`FramePasses._cancelled_away`): the read is ended as at the end of a pass,
the motor stops by itself as after any pass that stays, the vendor's line
period goes back, and a pass of 64 lines from there with AGOHOME lets the chip
bring the holder home; "scan finished" may read clear before that pass, as
after a cancelled whole pass. Each step ran on the scanner within the runs of
2026-12-10; the cancel followed by them has run only on the model.
The same holds for the strip preview, a pass that starts at the home sensor and
stays: until 2026-12-18 its short pass home still expected the loader bit set
(reg 0x101 dc, the holder was away: c4) and ended in `Aborted`, the holder left
in the strip. Found and fixed on the model (`test_widescan`), not run on the
scanner.

### The eject without the standby, and the next holder loaded (written 2026-12-10; the eject ran on the scanner 2026-12-10, the load after it stopped once and its change has not run)

The editor's Eject used the quit of `optiscan/quit.py`, which is what the
vendor driver does when the application quits: the half inch out, and the
chip put in standby (reg 0x31 bit 7 clear, 77). From there nothing of ours
starts: the scanner had to be switched off and on before the next holder
(2026-12-10 22:38: Eject, the holder pushed in again, Connect refused with
0x31 = 77, gpio 01: the insert byte waiting unread).

The vendor's eject button does not do that (see "Interrupt bytes and the
eject"): the same move, no standby, and the driver goes on waiting for byte
08 and loads the next holder the same way. Now:

- `quit.eject`: the quit without its two writes of 0x31 (the read stays).
  Expected after it, the holder pushed in again: 0x01 = 22, 0x02 = 18,
  0x03 = 00, 0x09 = 00, 0x31 = f7, 0x32 = 9f, 0x100 = f0, 0x101 = f8 (f0
  with the holder out): the state after the cold start but for 0x02 (the
  move's 18; the load writes its own) and the feed-finished bit
  (`load.AFTER_EJECT`, `after_eject_problem`). Taken from the quit read
  after the frame test (0x31 there 77 by the standby); 0x03, 0x09 and 0x100
  are what the quit writes or a pass leaves, not read after an eject. The
  check refuses anything else before a write.
- `load.Load(after_eject=True)`: the same load, with the feed-finished bit
  allowed in the status before it. After it the scanner is as after any load
  (0x33 = 0e brings 0x31 bit 7 back? not seen: if 0x31 stays 77 the load
  stops at its last check, with the holder already in).
- The editor: after Eject it reads the interrupt endpoint between jobs, as it
  does for the buttons; byte 08 (the holder pushed in) starts the load, any
  other byte is dropped. Connect in that state (`Driver.stage` "ejected")
  waits for the holder and loads it. The `scan` command still ends with the
  quit and its standby.

On the scanner 2026-12-10 23:04, the first time (the app; the scanner in
the state after a pass, the holder inside): the eject ran (about 1 s), 0x31
stayed f7; the holder was pushed in again 2 s later, byte 08 came and the
load began by itself. Its move in ran; on the way back the home sensor bit
was not back after 1.25 s and the load stopped the motor. Afterwards 0x01 =
22, 0x31 = f7, 0x32 = 99, 0x101 = f0: the holder inside, deeper than the
home sensor. Off, on, Connect (start and load) brought it back. How far the
holder had been pushed in, and whether it had been taken out first, was not
seen. **[hw]**

What was changed after it (not run on the scanner):

- The load after the eject gives the way back 2.5 s for the sensor bit and
  3 s for the motor (1.25 and 1.6 after the cold start). The eject leaves the
  holder half an inch (3090 steps, about 0.8 s) out of the home sensor, so a
  holder pushed in from there may start deeper than one at the slot after
  the start-up move; the vendor's load sets no limit of its own on the way
  back. A guess from the one stop; the stop message now says how long the
  move in took, and the editor's log has the last reads of reg 0x101.
- The eject also runs right after the load, with no pass made, as the
  vendor's eject button does (`quit.after_load_problem`: 0x02 = 1c, 0x03 =
  00, 0x101 = d8, the rest as after a scan; the status before the move d8 for
  f8). Before, the editor refused Eject after Connect ("not as a whole scan
  leaves it", 2026-12-10 23:17).
- From the state the load leaves only the eject goes: the quit with the
  standby from there is in no recording and is refused (2026-12-11).
- A held Eject button clears bits 6 and 2 of reg 0x31 (b3 for f7), and the
  editor ejects on that button's byte while it may still be held: the
  checks of the eject (`quit.after_scan_problem`, `after_load_problem` and
  the read of reg 0x31 in the sequence) let those two bits through, as the
  cold start's checks do. The quit with the standby refuses a held button
  before anything is sent: its write of reg 0x31 would carry the bits back.
  While the editor waits for the holder after the eject, a button's byte no
  longer stops the wait. Written 2026-12-11; not run on the scanner.

### Same film or a new strip after Eject (the editor, written 2026-12-10, not run on the scanner)

(No longer so: the question was taken out on 2026-12-12. After an Eject the preview is dropped, the scan stays open and the next
scans add to it until New strip is pressed. What follows is kept as it was written.)

Until now every load made the editor forget the frames of the preview before
(other film may be in the holder): the next Preview was a whole pass. When
the holder comes out (the page's Eject or the scanner's) and the page has
frames or a scan open, it now asks what goes in next:

- Same film (the holder was only taken out, the film as it lay): the next
  load keeps the frames of the preview before, and Scan these frames works
  without a new preview. Whether a holder loaded again lies at the same
  lines has not been checked on the scanner: the load ends on the home
  sensor, as every load does, so the frames should land within the few lines
  `late_lines` already puts right; after the film was moved in the holder,
  this is wrong, and a new preview (Alt+click Preview) is the way.
- New strip: the frames, the preview, the live picture and the open scan are
  forgotten, the page starts empty (`Station.new_strip`; the files stay on
  the disk). The New strip button next to Eject does the same at any time.

Not answered, a load forgets the frames as before, and the open scan stays.

### A holder deeper in than the home sensor: `eject` (2026-12-07)

A pass was cut short with the power button after 2912 lines at 7200 per inch
(0.4 inch past the depth of the load). Switched on again the scanner read as
after any power-on with a holder (gpio 00, 0x01 = 00, 0x32 = 86, 0x101 = 48).
The cold start then stopped where it selects the home sensor: reg 0x101 read
d0 for the d8 of every recording, reg 0x32 read 99 for 9d. So with the home
sensor selected bit 3 of reg 0x101 and bit 2 of reg 0x32 are clear when the
holder is deeper in than the load leaves it, as during the forward move of
the load. The start had sent no move; state left: 0x01 = 22, 0x31 = f7,
0x32 = 99, 0x101 = d0, gpio 01. **[hw]**

The vendor driver does not look at that read (`CScanApi::Register`: the
loader sensor is the only condition for the start-up move) **[mac]**.
`optiscan/start.py` now goes on as well; the one transfer that differs is the
write that selects the loader sensor again, 0x32 = 9b for 9f (9b is what the
vendor writes there with no holder). `python -m optiscan eject` is that start
under another name.

On the scanner, after off and on, about 19:42: reg 0x101 d8, d0 (home sensor), d8
(loader sensor), then the start-up move, 1.667 s, d9, f9, f8, d8; after it
0x01 = 22, 0x02 = 58, 0x31 = f7, 0x32 = 9f, 0x101 = d8, interrupt byte 08.
Two seconds later the scanner read as with no holder (0x31 = ff, 0x32 = 9b,
0x101 = d0). Whether the move pushed the holder out past the loader sensor or
the owner took it out was not asked. **[hw]**

`quit` does not start from the state a calibration leaves (0x01 = 02,
0x02 = 00, 0x32 = 9d or 1d): there too the way out is off, on and `eject`,
run so once after `calibrate --sensor-speed 1` (the holder came out).

### Motor stop (tested 2026-12-07)

`tools/stop_test.py`: cold start with a holder, and 0.5 s into the start-up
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

`optiscan/sequence.py` now stops that way (reg 0x02 read, written back without
bit 4; FEEDL = 1). Tested the same way on 2026-12-07, 0.5 s into the start-up
move: reg 0x101 read f9 (feed finished) 1 ms after the stop and f8 (motor bit
clear) after 0.14 s, steady for 3 s, no second count. After: 0x02 = 08,
0x09 = 08, 0x101 = f8. The owner heard a short move and then silence. **[hw]**

## Whole session

`optiscan/session.py` holds every transfer of a vendor session after the holder
load as functions: scan set-up, the seven calibration scans, the two shading
uploads, the pass, the return of the holder, quit. `tests/test_session.py`
builds the session from the start (`optiscan/start.py`), the holder load
(`optiscan/load.py`) and the measured values of
each trace (front-end codes, shading tables) and compares it with the trace: all control-OUT transfers, all
bulk OUT payloads and the size of every image read are equal in both traces,
4847 and 4851 items.
**[trace]**

What the two traces of a scan differ in:

- the front-end codes and the two shading tables (measured values);
- the lamp: the second trace switches it on with the holder load, the first
  only at scan set-up (see "Holder load");
- a two-byte SPI flash write after the scan (`0x8b`, index 0x0f): `fcff` in the
  first, `f8ff` in the second, one more bit cleared each time. It looks like a
  scan counter. This project does not send it.

The offset codes for the dark lines are the second offset result plus 14, 19,
16, and those for the white lines and the pass plus 9, 12, 10 on top of that:
the config's `LINEDARK` and `PIXELDARK` levels turned into offset steps (see
"From levels to codes").

`optiscan/calibrate.py` and `optiscan/scan.py` run that session as sequences: they
read what the vendor read, wait as it waited, and work the codes and tables
out from the data they get (`optiscan/afe.py`, `optiscan/shading.py`).
`tests/test_calibrate.py` and `tests/test_scan.py` play both recordings back
to them: every transfer equals the recorded one, and the codes they compute
from the recorded levels are the recorded codes.

On the scanner (2026-12-07, `python -m optiscan calibrate` after the holder load
of the night before, lamp off until then): all five scans answered as in the
recordings (reg 0x101 dc, cd, ed, fd/bd, dc around each). Black at unit gain
2513, 2611, 2516 at offset 0x80 and 5119, 5117, 5094 at 0xff, offsets 6, -4,
5; white 31091, 41131, 34662, gain codes 46, 37, 43; black at that gain 6660,
5078, 5942 and 13156, 10126, 11918, offsets -2, 1, 2. The recordings had
white 30990-31325, 41294-41796, 34843-35064 and gain codes 46/47, 37, 43.
The author heard no motor; the lamp cannot be seen from outside, the button
blinked as it does during a scan. Afterwards 0x01 = 02, 0x02 = 00, 0x03 = 20,
0x101 = d8.

The whole scan on the scanner (2026-12-07, `python -m optiscan scan` from the
state the holder load leaves, a strip of six colour negatives in the holder):
it ran to the end at the first attempt. Gain codes 46, 37, 43, offsets 15,
20, 18 for the dark lines and 24, 32, 28 for the pass; 36219 lines of 36219
in 202.8 s; the holder was back 15.4 s after the last data. Afterwards
0x01 = 22, 0x02 = 30, 0x03 = 20, 0x09 = 00, 0x31 = f7, 0x32 = 9d, 0x33 = 0e,
0x100 = f0, 0x101 = f8. That is not the state `scan` starts from (0x02 = 1c,
0x101 = d8 or dc), so a second scan is refused; whether one can follow
without a new load has not been tried. All six windows were found in the
data, 5083-5124 x 3486-3496, their edges within 18 lines and 5 pixels of the
recording; the pictures show the frames of the film with nothing cut and no
colour fringes. The author: everything sounded normal, the holder is inside
afterwards.
A scan with motor power off (the seven calibration scans) is refused unless
the run itself wrote reg 0x02 = 00 last. If the image data stops during the
pass or the holder is not back 25 s after the last data, the motor stop of
"Motor stop" is sent. `optiscan/frames.py` cuts the stored pass into pictures
(see "Image data").

End of the pass: `0x8d` (index 0, data 00), `03 = 20`, `01 = 22`; the chip then
brings the holder back by itself (reg 0x02 = 30 has AGOHOME) while the driver
polls 0x100 and 0x101 for about 12 s; then `02 = 30` and the four writes that
follow every move (`36 = fc`, `3a = 00`, `36 = fc`, `33 = 0e`).

### Quit after a scan

`optiscan/quit.py` (`python -m optiscan quit`) is the end of both recordings as a
sequence: `03 = 00` twice, 0x31 f7 written back as 77, the sensor block
(`32 = 9d`, `36 = fc`, `33 = 8e`, `32 = 9f`) with reg 0x101 reading f8
throughout, `09 = 08`, `02 = 18` with 3090 steps, the fast table of the scan
to both addresses, the start; reg 0x101 d9 for 0.77 s, f9 for 0.14 s, f8;
11 ms later `09 = 00`, 0x31 reads 77 and is written as 77. The vendor then
sends clear halt to the three endpoints; this code does not.
`tests/test_quit.py` replays both recordings. It starts only from the state a
whole scan leaves and stops the motor if the move takes more than 2 s or the
loader sensor bit drops.

On the scanner (2026-12-07, after the whole scan above): the move took
0.915 s, reg 0x101 f8, d9, f9, f8 as in the recordings. Afterwards 0x01 = 22,
0x02 = 18, 0x03 = 00, 0x09 = 00, 0x31 = 77, 0x32 = 9f, 0x33 = 8e, 0x100 = f0,
0x101 = f8. The author: the holder came out to the slot. So after a scan
this move is the eject. **[hw]**

## Holder load

The owner loads film by pushing the holder in until it stops; no button is
pressed. In the trace the scanner then sends one byte, `0x08`, on the interrupt
endpoint (the first value of the config key `ButtonID = 8,32,64,4,68`), and the
vendor application answers with the two load moves (6690 and 71490 steps). The
same byte also arrives once right after the application starts with a holder
in, and no load follows that one. **[hw] [cfg]**

Pushed in with the scanner initialised and no application running, the holder
is not moved by the scanner itself (see "On the scanner, no holder"). **[hw]**

`optiscan/load.py` is the load as code; `tests/test_load.py` runs it against the
two recordings of a scan the same way as the start, reads and pauses included.
**[trace]**

Run on the scanner 2026-12-07 after `optiscan start` (which found one byte 08 on
the interrupt endpoint and read it): `optiscan load` waited, the owner pushed the
holder in, the byte 08 came, and both moves ran: forward 1.666 s (vendor
1.666), back 1.165 s (vendor 1.11 and 1.12) with the sensor bit back after
1.044 s (vendor 0.99 and 1.01). Reg 0x101 went d8, d9, d1, f1, f0, d1, d9, d8,
as in the first recording. After: 0x01 = 22, 0x02 = 1c, 0x03 = 00, 0x09 = 00,
0x31 = f7, 0x32 = 9d, 0x33 = 0e, 0x100 = f0, 0x101 = d8. **[hw]**

Second run the same day, after the start with the holder left loaded: forward
1.666 s, back 1.222 s, sensor bit back after 1.106 s, same replies and the same
state afterwards. The back move was 0.06 s longer than in the first run; the
limit in `load.py` is 1.25 s for the sensor bit. **[hw]**

Third run, 2026-12-07 evening: the owner had the holder pushed in to the stop
before `start` and did not touch it afterwards (state before `start` as with
a holder at the slot: gpio 00, 0x01 = 00, 0x32 = 86, 0x101 = 48; whether it
was pushed in before or after power-on was not asked). `start` ran as always
(move 1.667 s, byte 08 read afterwards). Then, with nothing touched, the GPIO
read went to 01: a second byte waited. `load` found it to be 08 at once and
ran: forward 1.668 s, back 1.121 s, sensor bit back after 1.004 s, the same
replies and the same state afterwards. So with the holder at the stop the
scanner sends the insert signal again by itself after the start-up move.
**[hw]**

Switched on with no holder the scanner reads 0x32 = 82 (gpio 00, 0x01 = 00,
0x31 = ff, 0x101 = 40), against 86 with a holder in. **[hw]**

Two loads that failed, 2026-12-07 about 19:00, cause not found. **[hw]**

- Before them: the scanner was switched off and on with the holder left
  loaded by a `calibrate`; power-on state gpio 01, 0x32 = 86, 0x101 = 48,
  the eject button lit yellow. `start` ran as always (1.666 s), the holder
  came out, the owner said all the way; the byte waiting afterwards was 44,
  the second time after such a power-on.
- First failed load, right after that `start`: gpio 01 before it, `load` took
  the byte for 08 and ran at once. The forward move ran its time, but reg
  0x101 read d9, f9, f8: the sensor bit never dropped (a good load reads d9,
  d1, f1, f0). `load` sent the motor stop and went no further. The owner saw
  the holder go in and come out again; it ended outside.
- Second failed load: holder pushed in to the stop, scanner off and on (gpio
  00, 0x32 = 86, 0x101 = 48), `start` as always with byte 08 afterwards, then
  gpio 01 again and `load` at once: the same d9, f9, f8, the holder came out.
- After each: 0x01 = 22, 0x32 = 9d, 0x101 = d8, motor bit clear. The trail
  d9, f9, f8 is the one of the start-up move, which runs outwards.
- Third try, after another power cycle and `start` (byte 08): no byte waited
  (gpio 00), `load` was started first and the owner pushed the holder in
  while it waited. It ran: forward 1.666 s, back 1.228 s, sensor bit back
  after 1.111 s (limit 1.25 s), state as after any load.
- `load.py`, `start.py` and the shared sequence code were not changed that
  day, and the load of 18:50 had run with a byte waiting beforehand too. So
  "the byte waited before `load` started" is the one difference seen between
  the two that failed and the one that ran, and it does not explain them.
  Whether the holder was put in the same way round each time was asked and
  not answered. The vendor application was not tried on that holder.
- The motor stop of `load.py` has now been sent twice after a forward move
  that had already ended; the registers afterwards read idle. What it does to
  a motor still running is still not verified.

Further notes, 2026-12-07 evening. **[hw]**

- A third failed load of the same kind at about 21:20: reg 0x101 d9, f9, f8 on
  the forward move, the holder pushed in before or while `load` waited. The
  next try after a power cycle passed.
- `load` refuses, before any write, after a `start` made with no holder at the
  slot (0x02 = 78, 0x31 = ff, 0x32 = 9b, 0x100 = 70, 0x101 = d0; it wants 58,
  f7, 9f, f0, d8). What the vendor does when a holder is inserted after such a
  start is not implemented.
- Once the owner switched the scanner off and on and it re-attached to USB, but
  the chip kept its registers (0x01 = 22, 0x35 = 7b, PWRBIT set); after being
  left off for about ten seconds it came up clean (0x01 = 00, 0x35 = 00,
  0x101 = 48). So a short power-off may not reset the chip: always read
  `status` after a power cycle.

The GPIO read (0x8a, index 0x26fe) is 01 while a byte waits unread on the
interrupt endpoint and 00 otherwise: 01 after a start with a holder before the
byte was read, 00 after it was read, 00 in every state the vendor application
leaves (its thread reads the bytes). **[hw]**

| Step | Transfers | Pause after |
|---|---|---|
| signal | byte 0x08 on the interrupt endpoint | 500 ms (`LoaderDelayTime`) |
| home sensor | read 0x101 (d8); read 0x32 (9f), write with bit 1 clear (9d); read 0x100 (f0), 0x101 (d8) | |
| forward | `02 = 18, ae = 00, af = ff`, FEEDL = 6690; table to both addresses; `0f = 01`; read 0x101 until the motor bit clears: d9, d1 after 0.70 s (sensor bit drops), f1, f0; 1.67 s | 11 ms |
| | read 0x101 (f0) | |
| back | `02 = 1c`, FEEDL = 71490, LPERIOD = 30000, `1c = 00`, 0x8a to 0x92 = 00, `ae = 00, af = ff`; table to both addresses; `0f = 01`; read 0x101: d1, d9 after 1.00 s (sensor bit back), d8 after 1.12 s | 11 ms |
| lights | `36 = fc`, `3a = 00`, `36 = fc`, `33 = 0e`; read 0x101 (d8), 0x31 twice (f7), 0x100 (f0), 0x101 (d8) | |

The back move has MTRREV set and never reaches its step count: the chip stops
the motor by itself 0.12 s after the sensor bit returns, with FEEDFSH clear. If
the sensor did not answer, the motor would run on; `load.py` sends the motor
stop if the bit is not back after 1.25 s or the motor is not off after 1.6 s.
That stop is not verified on the scanner.

In the second recording the forward move is preceded by the whole register
table with `03 = 30` instead of the six registers: the vendor switched the lamp
on with the load, and reg 0x101 carries the lamp bit from there on (dd, d5, f5,
f4, dc). Why it did so in one session and not in the other is not known.
`load.py` does the first variant unless asked for the second.

The scanner keeps an unread byte: read on 2026-12-07 some minutes after a
start with a holder (the holder taken out since, nothing listening in between),
the interrupt endpoint returned 08 at once and then nothing for 3 s. **[hw]**
Whether that byte was the one from the start or one from taking the holder out
is not known. The vendor's listening thread reads the byte of the start right
away; `optiscan start` therefore empties the endpoint when it is done, so that
`optiscan load` does not take an old byte for a push. `load` also reads the
scanner's state again after the signal and before its first write.

## Our init, first writes (2026-12-07)

`python -m optiscan init` sends the vendor's first block (soft reset `0x0e = 00`,
base table, 0x114/0x115, two `0x8c` requests, 0x0b/0x13/0x0b, 0x0a, eight AFE
writes), then `0x03 = 00` and `0x02 = 58`, the values the vendor keeps while
idle. `tests/test_init.py` checks the block against the trace byte for byte.
The vendor's SPI flash requests (`wValue 0x8b`) are not sent. **[hw]**

Result on the scanner, started from a cold state (reg 0x01 = 00, 0x101 = 48):

- all writes accepted with `bRequest = 0xA0`
- of 118 registers read back, 113 return the written value; the other five are
  explained: 0x13 and 0x5e are rewritten later in the same block, 0x31, 0x32
  and 0x37 have hardware-driven bits and read f7, 9f and 35, the same values
  the vendor session shows
- reg 0x101 = d8 and steady for 2 s, the value the vendor driver reads after
  its own init; the holder did not move
- after: 0x01 = 22, 0x02 = 58, 0x03 = 00

## Safety

The scanner reports no holder position; the driver counts motor steps from a
known start. A wrong move can drive the holder against the end of its travel.
**[135i]** This project sends register writes only through a guard
(`optiscan/usbio.py`, `check_no_motion`) that refuses a motor start (reg 0x0F), a
scan start (reg 0x01 bit 0) and the SPI flash and reset requests unless the
caller names the write as a start. The sequences that do: the start-up move of
`optiscan/start.py`, the two moves of `optiscan/load.py`, and the scans of
`optiscan/calibrate.py` and `optiscan/scan.py` (only the pass has motor power on).

### Unwanted motor run, 2026-12-07

`python -m optiscan startup-move` (the command of that day, since replaced by
`start`) was run with the holder out. State read before any
write: gpio 01, 0x01 = 22, 0x31 = ff, 0x32 = 9b, **0x101 = d0** (initialised earlier
by our own `init` with a holder in and not switched off since; loader sensor bit
clear, where the earlier runs had d8).
Sent: SET_CONFIGURATION, the init block, the base table a second time with
0x114/0x115, two `0x8c`, 0x0b/0x13/0x0b. The next read of 0x101 gave **f1**
(feed finished, motor running), the replay stopped there and wrote `09=00`,
`31=f7`, `32=9f`, `03=00`, `02=58`. `0x0f = 01` was not sent and no motor table
had been uploaded. The motor ran with a loud whine until the owner switched the
scanner off. **[hw]**

After the power cycle the scanner reads gpio 00, 0x01 = 00, 0x02 = 00,
0x03 = 8f, 0x31 = ff, 0x32 = 82, 0x100 = 70, **0x101 = 40**: the loader sensor
bit is clear in the cold state too (the first init started from 0x101 = 48).
**[hw]**

The sensor bit was clear because the holder was out (see "Status registers"):
the run was made without the holder on the wrong belief that the bit reads the
same with and without one. The vendor makes no start-up move without a holder,
so the move attempted that day was not a vendor operation in that state anyway.

### Cause: start-up block sent again after the holder was removed

The vendor application does the same thing in the same situation
(`captures/2026-12-07-relaunch/`, recorded with the device and interface calls
of the tracer): **[trace]**

1. `1-holder.log`: scanner just powered on, holder in. Normal start with the
   start-up move, then quit. State left behind, read by us afterwards: gpio 00,
   0x01 = 22, 0x02 = 18, 0x03 = 00, 0x31 = 77, 0x32 = 9f, 0x101 = f8.
2. The holder was taken out with the scanner left on: 0x101 = f0, 0x31 = 7f,
   0x32 = 9b, 0x02 still 18 (motor power on).
3. `2-holder-removed.log`: the application was started again. It sent
   `0e=00`, the base table, 0x114/0x115, two `0x8c`, 0x0b/0x13/0x0b, its SPI
   flash requests, `0a=48` and eight front-end writes; its first read of 0x101,
   at 0.83 s, gave **f1**. The motor whined until the owner switched the scanner
   off 6 s later. There is no `0f=01` anywhere in the recording and no motor
   table upload before the f1. (The 15038 transfers that failed after power-off
   are left out of the saved log.)

So the run of 2026-12-07 was not caused by anything our code does differently
from the vendor. What the two cases share: the chip had been initialised with a
holder at the slot and still had motor power on (0x02 = 58 after our `init`,
18 after a vendor session), the holder was then removed, and the start-up block
was written again without a power cycle. Ruled out as causes:

- the missing holder alone: a vendor start from power-on with no holder is
  quiet ("Vendor start with no holder");
- SET_CONFIGURATION: the vendor calls `SetConfiguration 1` on every open,
  right after `USBDeviceOpen`;
- the requests we do not send (`0x8b`): they are SPI flash access only
  (`CIOUSB::SPI_init`, `SFlash_RDID`, `SFlash_Read`), and the vendor run with
  them whined too;
- the pause between the two passes of the base table: the vendor's motor was
  already running before its second pass.

Not known: which write of the first pass starts the motor in that state. The
base table sets AGOHOME, MTRPWR and FASTFED in reg 0x02 (0x78), which is the
likely one, but from power-on with no holder the same write moves nothing, so
something left by the earlier session takes part (motor power, the tables in
chip memory or the step counters). Not tested: the same re-start with the
holder still in.

Rule since then: no register is written unless the scanner is in its power-on
state (gpio 00, 0x01 = 00, 0x03 = 8f, 0x101 = 48 or 40). `start` checks this
before its first write (`cold_state_problem` in `optiscan/start.py`), and the
sequence itself stops before any write if reg 0x03 does not read 8f; run
against the recording of the vendor's faulty restart it sends nothing. `init`
also wants the loader sensor bit set (`why_not_writable`), the only state it
has been sent in. A scanner
that has been initialised by anyone, the vendor application included, is
switched off and on before the next start. For users of the vendor application
the same applies: after pulling the holder out, switch the scanner off and on
before starting QuickScan Plus again.

### A pass cancelled from the editor (2026-12-09 22:03, once)

Cancel was pressed 8.8 s into a whole pass at 3600 lines per inch, exposure 2,
after 336 of 36219 lines. `Scan._cancelled_home` sent the end of a whole pass
early (the read ended, the scan bit cleared, reg 0x02 left at 30). The motor
stopped within the wait and the registers read as after a whole pass but for
two: 0x33 = 2e (0e after a whole pass) and 0x101 = e8 (f8: the "scan finished"
bit is clear). The driver expected f8 there, took the holder for not back and
sent nothing more, so the editor asked for the power switch and `quit` refused
the state. **[hw]** for the registers; whether the holder stood at the home
sensor was not looked at.

Written after it, not run on the scanner: the holder return of a cancelled
pass takes e8 as well as f8 (`STATUS_BACK_CUT`), and `quit` starts from
0x33 = 2e and 0x101 = e8 too, so that the editor brings the holder out after
a cancel. Whether the registers written after the return put 0x33 back to 0e
is not known.

Stop that keeps the holder in (written 2026-12-12, not run on the scanner): the Stop of the editor's Preview and Scan
buttons ends the pass the same way and sends nothing after the holder is home; the Eject button during a pass (and
the scanner's own) still brings it out. The next pass starts from what the cut pass left:
`calibrate.after_pass_problem` takes reg 0x33 = 2e and reg 0x101 = e8 or c8 as the state after a pass, and a run
begun after a pass takes the status with "scan finished" clear wherever it takes it set, because it is not known
which transfer sets the bit again. The writes are those of any pass after a pass. If the chip answers otherwise the
run stops by its own checks, and the eject from the cut state has run.

A second cancel, in the first lines of a pass (2026-12-10 00:04, once; 16 of 36219 lines taken): the motor was off and
reg `0x101` read `c8`: the home sensor on, "scan finished" and "feed finished" both clear. The holder had not left the
sensor, so the chip had no way back to make and no feed to finish. The driver of that day took only `f8` and `e8`,
stopped there and the editor refused Eject. `scan.STATUS_BACK_AT_ONCE` (`c8`) is now taken as a holder at home after a
cancel, by the wait for the holder and by `quit`. The quit move from `c8` has not been run on the scanner.

## A strip without idle moves (written 2026-12-12, ran on the scanner the same day)

The author's wish of 2026-12-12: fewer moves of the holder that take no picture, more work on the computer. What
moves today in the editor, from the code and the sections above: the load (in and back), the preview pass (17 s),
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
  "There and back in the editor");
- where the picture of a backward pass started at the far end lies against the preview: `from_far_end` starts the
  first pass at the line the arithmetic gives (3019 x 12, held to the 36219 of a whole pass); a backward pass lay
  75 to 93 lines off a forward one. The frames must be laid by their pictures;
- `home_now` and a cancel in a backward pass that stays: a short backward pass with AGOHOME (64 lines).

Not solved: there is no fast move backward (none has run above 80 % of the curve), so the first pass begins at the
far end whatever lies between it and the last frame chosen (700 lines, 12 s at exposure 2.9, when the last frame
of the holder is chosen; a whole frame, 90 s, for every frame left out at that end), and a frame left out in the
middle is crossed by its neighbour's pass. When not every frame has the next exposure, the holder comes home and
those frames are passed from there (`there_and_back`). A scan that begins and ends its picture with backward
passes takes its sharpness along the holder from them: "What the join keeps of the grain" has one run in which a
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
  134.7 and 269.4 s, 0.5 s of pause before each, return 10.8 s. `tools/merge.py`: the second backward pass lies on the
  first to -1.3..0.0 lines; the forward pass 78.6..90.6 lines off them (26 of 29 blocks match in both).

Found on the way: the check of the passes refused the real preview (3019 lines at 300 dpi are 36228 lines of 3600,
nine more than a whole pass of 3600 has; the tests had a short preview) - a "home" pass may be the vendor's whole
pass. A pause of `TURN_PAUSE` = 0.5 s with the motor stopped comes before every pass that runs the other way than
the pass before it (the author's wish).

Where the picture lies: the frame scanned backward right after the preview has its picture 108 and 120 lines (two
runs) later than the lines it was sent over, measured against the preview (`late_by_preview` in `app/scanner.py`;
the far edge of the film agrees: line 35297 by the arithmetic, 35400 in the preview). `from_far_end` therefore sends
the bounds between the frames `FAR_END_EARLY` = 110 lines earlier, and the editor lays each frame where its picture
is in the preview.

The editor (`app/scanner.py`, `Station.one_way`): Preview is `Driver.strip_preview` (the picture of the strip comes
when the rows are joined, not line by line); Scan at 3600 or 1800 dpi with the holder waiting is
`Driver.strip_frames` over `framescan.from_far_end`; a single backward pass of a frame is turned round in
`join_passes`. Anything else that starts at the home sensor (Eject, a new preview, an Ultra scan, a preview of
frames, the calibration) brings the holder home first (`strip_home`); so does a wait of more than
`STRIP_WAIT_SECONDS` = 600 s after the preview and the closing of the app. Not run on the scanner: the editor's own
path, more than one frame in a chain, frames with different numbers of exposures, the wait limit.


### A preview from where the holder stands (written 2026-12-12, not run on the scanner)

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

### Every scan from where the holder stands (written 2026-12-12, not run on the scanner)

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

### One plan from wherever the holder stands (written 2026-12-13, not run on the scanner)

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
  ("What the join keeps of the grain") and is what `there_and_back` will do once the app is built from the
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

What the join does about it (`tools/merge.py`, `after_overflow`): in a longer pass, from the first run of 32
clipped pixels of a channel in a line to the end of that line, that channel is not used. Frames joined before
this keep their patches until they are scanned again. Not done: keeping the exposure of the extra passes, or of
the red channel alone (the shutter per channel, `TGMODE`), below the point where a channel overflows.

### The run of 2026-12-13 on the scanner: what the strip plans do and where their pictures lie **[hw]**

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

`GET /api/scanner/negative` (`app/handover.py`) is the frame as an uncompressed 16-bit RGB TIFF: the samples cut as the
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

## The OpticFilm 8200i Ai

`07b3:1825`, version 0702. Read from one owner's recordings of VueScan 9.8.60 on Windows and on a Mac (issue 15,
2026-12-20; Scanner Tester 0.6.1; `recordings/8200i-banenaa`). `optiscan/driver8200i.py` is the driver, run by the owners
of two units (below); `optiscan/of8200i.py` holds the Windows program's scan as functions of the measured values;
`tests/test_of8200i.py` rebuilds all 21 whole scans of the Windows recordings from it, transfer for transfer (600 to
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

**The driver** (`optiscan/driver8200i.py`, written 2026-12-20; every step has since run on owners' scanners, below) sends those lists, works the
calibration out on the way and starts only from a scanner at rest at home. Its limits: the reference has to report
between 0.6 and 1.6 s (recorded: 0.93 to 1.00), a feed may take half as long again as recorded, the way home 8 s. A pass
that goes wrong ends as the cancelled one and the chip brings the carriage home; any other move is stopped with the
program's own motor stop, and the carriage then stands away from home. From there either the scanner is switched off and on, or
the step `8200i-home` brings it back ("The way home" below). Since 2026-12-22 (made-up scanner only): a clear home bit (reg 0x101
bit 08) reads as "away" whatever the other registers say; Ctrl-C or one read that fails while the chip brings the carriage home is
waited out, and only a carriage that does not come within the limit has its motor stopped; a scan that stops puts the infrared
light out (reg 0x37 bit 2); a scanner whose lamp another program left on is started again before a scan. On the made-up scanner of `tests/test_driver8200i.py`, given
the lines of a recorded colour and a recorded infrared scan, it sends what the program sent, but for the smoothed dark
levels. The scanner tester offers it to an owner on a Mac, a command at a time. Its windows are the recorded ones at 600, 1200, 1800,
2400, 3600 and 7200 (6881 lines of the owner's frame); `exposure=2` doubles
the line period on the calibration of a single exposure, as VueScan's multi-exposure pass (colour only). 1800 (a feed of 13528,
1720 lines) and 2400 (13524, 2293 lines) are from `171525-ladder`, added 2026-12-22 and not run by us; the editor takes 1800 and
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
  ours of 6881 has not run on a scanner.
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
recorded after it: a trial has to make one at once.

**A scanner already started** (the step `8200i-restart`, written 2026-12-22, run on no scanner). VueScan sends its start-up block at
every opening: all 11 Windows logs of 2026-12-20 begin with it, sent to a scanner at home with its motor off. So a scanner that
another program, or an earlier run of ours, left started gets the block again before the first scan. A build without that
step asks for the switch, as before.

**The buttons** (`171752-buttons`): IntelliScan gives 40 (15.470 s), QuickScan 08 (22.330 s). In the editor they scan the frame and
make the preview.

**Exposure by the frame** (2026-12-21, worked out on banenaa's recorded passes of one frame; not run on a scanner). The
shading table brings open light to 1.02 of full scale at exposure 1 and stays so for a longer one, so a sample grows with
the exposure and the scale of the file ends first: before the converter's (1.07 times open light) and before the well a
135's pixel has (`meter.WELL`; an 8200i's is not measured).

- The preview at 600 gives the thinnest place of the same frame at 1200 (exposure 1) as 32479, 15208, 8692 against
  32626, 15257, 8732: within 1 %. At 0.9 of full scale the film took exposure 1.8 in red, 3.9 in green, 7 in blue.
- Exposure 2 against 1 at 1200 (`171403-exposure`): about 400 counts do not grow with the exposure (`editor8200i.BLACK`); above
  them 2.00 times in the dense places and 2.06 at 25000 counts. Red ran full in 0.9 % of the picture at 2. `editor8200i.scaled`
  brings a pass back to exposure 1 with light x (1 + 0.07 x light / 65535) above the black (`GROWS`, 2026-12-22): within 1.5 % of the
  pass at 1 from 2000 counts up, where a straight line was up to 4.8 % off. The calibration's own black (what it adds for the
  white lines times the mean gain of the shading table) is 340, 310, 305 and fits the two passes worse, blue most.
- The two joined by `tools/merge.py` lie 0 to 0.2 lines and no pixel apart; noise with the grain in it in the dense places
  0.97, 0.88, 0.91 of the pass at 1 alone.

`editor8200i.advise` gives the exposures, `Station._hand_passes` makes the passes: Auto takes the preview's, or makes a
quick pass at 600 first, and checks it on the first pass (the holder may have been pushed on); OptiScan passes the frame
again at the limits of green and blue, up to 3600 dpi. The line period is `LINE_PERIOD` x the exposure in steps of 16
ticks, up to 8, at 7200 up to 4.6 (a step of the carriage has to fit 16 bits of a motor table). Every frame is stored on
the scale of exposure 1, so that a film scanned at several exposures has one film base.

**Infrared at a lower resolution** (2026-12-21, the same owner's frame; a question of time). The editor makes the infrared
pass at 1200 dpi whatever the frame's resolution (`editor8200i.INFRARED_DPI`), and `infrared_layer` lays it on the finer
colour pass. A scan takes 14 s at 1200, 28 to 29 s at 3600 and 88 s at 7200, of which 8 to 9 s are the calibration and the way. No
infrared pass at 1200 is recorded (600 and 3600 are) and none has run on a scanner. The window and the steps are the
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
its logs and notes were read for facts, nothing of its code is in ours. The driver is the 8200i's (`optiscan/driver8200i.py`) on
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

**Not tried**: 600 and 7200 dpi (their values follow from the formulas, checked against pyopticfilm's lists); exposures other than 1, 2 and 4;
the way home of a carriage left away, for which the driver asks for the switch. The editor's Preview is made of a pass at 1200
(`Profile.preview_dpi`), so it needs no 600.
