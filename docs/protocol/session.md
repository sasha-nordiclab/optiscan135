# Start, load, eject and quit

The order the scanner has to be talked to in, from switching on to standby, what it answers at each step, and what goes wrong when the order is broken. Read "Safety" here before sending anything.

Part of the [protocol notes](../protocol.md); the marks in square brackets that say where a statement comes from
are explained there.

## Safety

The scanner reports no holder position; the driver counts motor steps from a
known start. A wrong move can drive the holder against the end of its travel.
**[135i]** This project sends register writes only through a guard
(`optiscan/plustek/chip/usbio.py`, `check_no_motion`) that refuses a motor start (reg 0x0F), a
scan start (reg 0x01 bit 0) and the SPI flash and reset requests unless the
caller names the write as a start. The sequences that do: the start-up move of
`optiscan/plustek/sequences/start.py`, the two moves of `optiscan/plustek/sequences/load.py`, and the scans of
`optiscan/plustek/sequences/calibrate.py` and `optiscan/plustek/sequences/scan.py` (only the pass has motor power on).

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

The sensor bit was clear because the holder was out (see ["Status registers"](chip.md#status-registers)):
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
  quiet (["Vendor start with no holder"](#vendor-start-with-no-holder-2026-12-07));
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

Rule since then: the start-up registers are written only to a scanner in its power-on
state (gpio 00, 0x01 = 00, 0x03 = 8f, 0x101 = 48 or 40); each later step checks for the state it follows. `start` checks this
before its first write (`cold_state_problem` in `optiscan/plustek/sequences/start.py`), and the
sequence itself stops before any write if reg 0x03 does not read 8f; run
against the recording of the vendor's faulty restart it sends nothing. `init`
also wants the loader sensor bit set (`why_not_writable`), the only state it
has been sent in. A scanner
that has been initialised by anyone, the vendor application included, is
switched off and on before the next start. For users of the vendor application
the same applies: after pulling the holder out, switch the scanner off and on
before starting QuickScan Plus again.

## Our init, first writes (2026-12-07)

`python -m optiscan init` sends the vendor's first block (soft reset `0x0e = 00`,
base table, 0x114/0x115, two `0x8c` requests, 0x0b/0x13/0x0b, 0x0a, eight AFE
writes), then `0x03 = 00` and `0x02 = 58`, the values the vendor keeps while
idle. `tests/driver/test_init.py` checks the block against the trace byte for byte.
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

## Vendor start with no holder (2026-12-07)

`captures/2026-12-07-no-holder-start/usb.log`: scanner just powered on, no
holder, application started, left idle about ten seconds, quit. Quiet. **[hw]**

- The two start-up passes are the same transfers as with a holder. After them
  0x101 reads d0 (d8 with a holder) and 0x31 reads ff (f7 with a holder).
- The standby and sensor block (see ["Cold start, step by step"](#cold-start-step-by-step)) follows as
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

## Cold start, step by step

`optiscan/plustek/sequences/start.py` is the vendor's start as code; `tests/driver/test_start.py` runs it
against four recordings of the vendor application (three with a holder, one
without) with the recording standing in for the scanner. Every transfer the
code makes is the next one in the recording, reads included, and every pause of
the vendor's is there within 4 ms. Left out are the SPI flash requests and the
interrupt endpoint. Not run on the scanner (it has since, on 2026-12-07: the three parts below). **[trace]**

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

The bits are the ones the vendor config names (see ["Status registers"](chip.md#status-registers)): the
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
move by half an inch (see ["Interrupt bytes and the eject"](#interrupt-bytes-and-the-eject)). An earlier version
of these notes named `CAsic::HolderHomeCarriage` for it; that function is
called too, but takes its distance from config keys this model does not have.

## Holder load

The owner loads film by pushing the holder in until it stops; no button is
pressed. In the trace the scanner then sends one byte, `0x08`, on the interrupt
endpoint (the first value of the config key `ButtonID = 8,32,64,4,68`), and the
vendor application answers with the two load moves (6690 and 71490 steps). The
same byte also arrives once right after the application starts with a holder
in, and no load follows that one. **[hw] [cfg]**

Pushed in with the scanner initialised and no application running, the holder
is not moved by the scanner itself (see ["On the scanner, no holder"](#on-the-scanner-no-holder-2026-12-07)). **[hw]**

`optiscan/plustek/sequences/load.py` is the load as code; `tests/driver/test_load.py` runs it against the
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

## Whole session

`optiscan/plustek/chip/session.py` holds every transfer of a vendor session after the holder
load as functions: scan set-up, the seven calibration scans, the two shading
uploads, the pass, the return of the holder, quit. `tests/driver/test_session.py`
builds the session from the start (`optiscan/plustek/sequences/start.py`), the holder load
(`optiscan/plustek/sequences/load.py`) and the measured values of
each trace (front-end codes, shading tables) and compares it with the trace: all control-OUT transfers, all
bulk OUT payloads and the size of every image read are equal in both traces,
4847 and 4851 items.
**[trace]**

What the two traces of a scan differ in:

- the front-end codes and the two shading tables (measured values);
- the lamp: the second trace switches it on with the holder load, the first
  only at scan set-up (see ["Holder load"](#holder-load));
- a two-byte SPI flash write after the scan (`0x8b`, index 0x0f): `fcff` in the
  first, `f8ff` in the second, one more bit cleared each time. It looks like a
  scan counter. This project does not send it.

The offset codes for the dark lines are the second offset result plus 14, 19,
16, and those for the white lines and the pass plus 9, 12, 10 on top of that:
the config's `LINEDARK` and `PIXELDARK` levels turned into offset steps (see
["From levels to codes"](calibration.md#from-levels-to-codes)).

`optiscan/plustek/sequences/calibrate.py` and `optiscan/plustek/sequences/scan.py` run that session as sequences: they
read what the vendor read, wait as it waited, and work the codes and tables
out from the data they get (`optiscan/plustek/chip/afe.py`, `optiscan/plustek/chip/shading.py`).
`tests/driver/test_calibrate.py` and `tests/driver/test_scan.py` play both recordings back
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
without a new load has not been tried (it can: that evening after a prescan, ["Prescan and a second scan"](passes.md#prescan-and-a-second-scan-written-2026-12-07-each-run-once-that-day), and
after a whole pass on 2026-12-08, ["The modes against each other"](pictures.md#the-modes-against-each-other-and-against-the-vendor-program-2026-12-08)). All six windows were found in the
data, 5083-5124 x 3486-3496, their edges within 18 lines and 5 pixels of the
recording; the pictures show the frames of the film with nothing cut and no
colour fringes. The author: everything sounded normal, the holder is inside
afterwards.
A scan with motor power off (the seven calibration scans) is refused unless
the run itself wrote reg 0x02 = 00 last. If the image data stops during the
pass or the holder is not back 25 s after the last data, the motor stop of
["Motor stop"](holder.md#motor-stop-tested-2026-12-07) is sent. `optiscan/film/frames.py` cuts the stored pass into pictures
(see ["Image data"](calibration.md#image-data)).

End of the pass: `0x8d` (index 0, data 00), `03 = 20`, `01 = 22`; the chip then
brings the holder back by itself (reg 0x02 = 30 has AGOHOME) while the driver
polls 0x100 and 0x101 for about 12 s; then `02 = 30` and the four writes that
follow every move (`36 = fc`, `3a = 00`, `36 = fc`, `33 = 0e`).

### Quit after a scan

`optiscan/plustek/sequences/quit.py` (`python -m optiscan quit`) is the end of both recordings as a
sequence: `03 = 00` twice, 0x31 f7 written back as 77, the sensor block
(`32 = 9d`, `36 = fc`, `33 = 8e`, `32 = 9f`) with reg 0x101 reading f8
throughout, `09 = 08`, `02 = 18` with 3090 steps, the fast table of the scan
to both addresses, the start; reg 0x101 d9 for 0.77 s, f9 for 0.14 s, f8;
11 ms later `09 = 00`, 0x31 reads 77 and is written as 77. The vendor then
sends clear halt to the three endpoints; this code does not.
`tests/driver/test_quit.py` replays both recordings. It starts only from the state a
whole scan leaves and stops the motor if the move takes more than 2 s or the
loader sensor bit drops.

On the scanner (2026-12-07, after the whole scan above): the move took
0.915 s, reg 0x101 f8, d9, f9, f8 as in the recordings. Afterwards 0x01 = 22,
0x02 = 18, 0x03 = 00, 0x09 = 00, 0x31 = 77, 0x32 = 9f, 0x33 = 8e, 0x100 = f0,
0x101 = f8. The author: the holder came out to the slot. So after a scan
this move is the eject. **[hw]**

### Interrupt bytes and the eject

`CScan::WaitInterruptEvent` reads one byte from the interrupt endpoint every
50 ms and compares it with each value of `ButtonID = 8,32,64,4,68`; the entry
of `ButtonIDMask = 0x20,0x10,0x10,0x10,0x100` at the same place says what to
do. Bytes that come during a scan are dropped. **[mac]**

| Byte | Mask | What the driver does |
|---|---|---|
| 08 | 0x20 | holder pushed in: the load (["Holder load"](#holder-load)) |
| 20, 40, 04 | 0x10 | nothing in the scanner; the application is told button 2, 3 or 4 (Positive, Negative, Custom; which is which is the application's business) |
| 44 | 0x100 | eject |

One 135i (the third owner's) gives 48 for Eject and 28 for Custom, and no byte for a holder pushed in (["Pins that differ from
one 135i to another"](opticfilm-135i.md#pins-that-differ-from-one-135i-to-another-2026-12-21)); `driver.BUTTONS` and `driver.EJECT_BYTES` have both. An 8200i has two buttons of its own, 40 and 08
(["The OpticFilm 8200i Ai"](opticfilm-8200i.md#the-opticfilm-8200i-ai)).

The eject, as the driver has it (not recorded, not sent by this project):
wait 500 ms; only if a load was made in this session: home sensor selected
(reg 0x32 bit 1 low); if the home sensor bit of reg 0x101 is clear, the second
load move again (back to the sensor); holder light off; reg 0x32 bit 1 high;
if the loader sensor bit is set: BACKSCAN on, half an inch out (`02 = 18`,
3090 steps), BACKSCAN off. Nothing is initialised again afterwards: the
driver goes on waiting for byte 08 and loads the next holder the same way.
The quit of ["Quit after a scan"](#quit-after-a-scan) ends with the same move.

Seen a second time 2026-12-07 evening, again after a power-on with the
holder left loaded and the start-up move: 44, where a start with the holder
at the slot leaves 08.

So byte 44 is the eject button. Why one waited after the power-on with the
holder left inside (above) is not explained by the driver.

Limits in the vendor's load: after each move it waits up to 1.5 s for the
motor bit to clear and then goes on whatever the result; it sends no stop.
If the loader sensor bit is still set after the first move, it pushes the
holder back out instead of making the second.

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

Checked on the model of the scanner only (`tests/driver/test_driver.py`). Whether a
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
2026-12-10; the cancel followed by them has run only on the model. (On 2026-12-13 a Stop in a pass of the strip ran on
the scanner, the holder home after it: ["The run of 2026-12-13"](strip.md#the-run-of-2026-12-13-on-the-scanner-what-the-strip-plans-do-and-where-their-pictures-lie-hw).)
The same holds for the strip preview, a pass that starts at the home sensor and
stays: until 2026-12-18 its short pass home still expected the loader bit set
(reg 0x101 dc, the holder was away: c4) and ended in `Aborted`, the holder left
in the strip. Found and fixed on the model (`test_widescan`), not run on the
scanner.

### The eject without the standby, and the next holder loaded (written 2026-12-10; the eject ran on the scanner 2026-12-10, the load after it stopped once and its change has not run)

The editor's Eject used the quit of `optiscan/plustek/sequences/quit.py`, which is what the
vendor driver does when the application quits: the half inch out, and the
chip put in standby (reg 0x31 bit 7 clear, 77). From there nothing of ours
starts: the scanner had to be switched off and on before the next holder
(2026-12-10 22:38: Eject, the holder pushed in again, Connect refused with
0x31 = 77, gpio 01: the insert byte waiting unread).

The vendor's eject button does not do that (see ["Interrupt bytes and the
eject"](#interrupt-bytes-and-the-eject)): the same move, no standby, and the driver goes on waiting for byte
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
`optiscan/plustek/sequences/start.py` now goes on as well; the one transfer that differs is the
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
