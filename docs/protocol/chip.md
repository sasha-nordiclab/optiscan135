# The chip, its USB requests and registers

What goes over the cable: the kinds of transfer, the registers with names, the vendor's settings file, its log and how its traffic is recorded, the system clock.

Part of the [protocol notes](../protocol.md); the marks in square brackets that say where a statement comes from
are explained there.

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
**[hw]**. Writes have not been tried. (Since 2026-12-07 they have, with `0xA0`:
["Our init, first writes"](session.md#our-init-first-writes-2026-12-07).)

| Operation | Dir | wValue | wIndex | Data | Source |
|---|---|---|---|---|---|
| Register read | IN | `(reg & 0x100) \| 0x8E` | `(reg_lo << 8) \| 0x22` | 2 bytes: value, `0x55` | [mac] [135i] |
| Register write (single) | OUT | `(reg & 0x100) \| 0x83` | 0 | reg_lo, value | [mac] [135i] |
| Register write (batch) | OUT | `0x83` / `0x183` | 0 | (reg, value) pairs, at most 64 bytes | [mac] [135i] |
| Bulk transfer setup | OUT | `0x82` | — | 8-byte descriptor | [mac] [135i] |
| End of read transaction | OUT | `0x8D` | — | 1 byte | [mac] |
| GPIO read | IN | `0x8A` | `0x26FE` | 1 byte | [135i] [hw] |
| Clock switch | OUT | `0x8C` | `0x10` system clock, `0x13` AHB clock | 1 byte, `0a` to `0e` for 24 to 60 MHz (["The system clock"](#the-system-clock-read-2026-12-18)) | [mac] [trace] |
| Hardware reset | OUT | `0x8B` | 4 | 1 byte. **Never sent by us**: the vendor's requests to the SPI flash have the same `wValue`, and `chip/usbio.py` refuses them all | [mac] |

The register read has a second form in the driver (`wValue 0x8A`,
`wIndex (reg << 8) | 0x0A`) that the normal path does not select. **[mac]**

The GPIO read returns `0x00` on this scanner after power-on and `0x01` after
init, so it reflects state, not the model. **[hw]** The 135i project calls this
value "chip id" and reports `0x01`; SANE's genesys backend names request `0x8A`
`GPIO_READ`.

Image and table data use bulk endpoints (`0x81` IN, `0x02` OUT), buttons and
sensor events the interrupt endpoint `0x83`. **[135i]** Not verified here.
(Since then it is: the recording of 2026-12-06 has all three
(["USB trace of a vendor scan"](#usb-trace-of-a-vendor-scan)), and our scans go this way
since 2026-12-07 (["Whole session"](session.md#whole-session)).)

## Status registers

Named by the vendor config; none verified by us yet. **[cfg]** (Since
2026-12-07 the loader sensor was seen to follow the holder
(["Register names"](#register-names)), and our start, which uses the first four, has run
(["Cold start, step by step"](session.md#cold-start-step-by-step)).)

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

`tools/vendor/vendor_config.py` decodes the plist: 116 base register pairs, 8 AFE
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
  `captures/2026-12-06-vendor-scan/`; compare them with `tools/vendor/regdump.py`.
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
- `tools/vendor/tracelog.py`: prints the log as register writes, reads, polls and moves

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

## The system clock (read 2026-12-18)

Read by an agent in the vendor's driver (Ghidra, both versions), the recordings and SANE's headers for the GL124 and
GL846; no datasheet of the GL126 was found. Its notes: `local/notes/clock/clock.md`. Nothing was sent to a scanner.
**[mac]** **[trace]** **[sane]**

- Reg 0x0b bits 7-5 are `CLKSET`: 24, 30, 40, 48, 60 MHz = 0-4, from the 12 MHz crystal by a PLL; bit 3 `ENBDRAM`,
  bits 2-0 the memory size. 4c = 40 MHz (the 135's scan), 6c = 48 MHz (start, idle, moves), 8c = 60 MHz (the
  135i's scan). The driver always sends the clock as three writes: reg 0x0b and the two requests 0x8c at index 0x10
  (system clock) and 0x13 (AHB clock), 0a-0e for 24-60 MHz. What `optiscan/plustek/chip/session.py` calls `_end_access(0x0D)` and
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
