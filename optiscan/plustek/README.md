# `optiscan/plustek`: the Plustek scanners

Everything that is sent to a scanner is here. The package above is described in [its README](../README.md), how
the parts of the program fit in [architecture.md](../../docs/architecture.md), and what is known about the protocol
in the [protocol notes](../../docs/protocol.md). The words of the trade are in the [glossary](../../docs/glossary.md).

## The scanners

| Model | USB id | Its own code | How the film moves | State |
|---|---|---|---|---|
| OpticFilm 135 | `07b3:1422` | `sequences/`, `driver.py` | A motor draws the holder in and moves it. | Works. |
| OpticFilm 135i | `07b3:1436` | `model135i/` (and 135i branches in `sequences/` and `chip/`) | A motor moves the holder, as on the 135. | Experimental. |
| OpticFilm 8200i Ai, SE | `07b3:1825` | `model8200i/` | The holder is pushed by hand; a carriage moves inside. | Experimental. |
| OpticFilm 8300i | `07b3:181f` | `model8200i/` | As the 8200i. | Experimental. |

The author has only the 135; the others run on owners' scanners. What is tested is in the
[project README](../../README.md#state-of-the-project), which step ran on which scanner in [plan.md](../../docs/plan.md),
the [135i notes](../../docs/protocol/opticfilm-135i.md) and the
[8200i and 8300i notes](../../docs/protocol/opticfilm-8200i.md).

## Layers, from the bottom

1. `models.py`: which scanners there are, what differs between them, and which steps may be sent to each. (Its own
   tables come from `chip/tables.py`, `chip/motor_tables.py` and `chip/shading.py`, which import nothing of the package.)
2. `chip/`: the chip (a GL126): USB transfers, registers, tables, and the parts every sequence is made of.
3. `sequences/`: one file for each thing the 135 is made to do, with the 135i's variants beside it.
4. `driver.py` and the model folders: the calls a program makes. `Driver` in `driver.py` is the 135's; on connect the
   object becomes a `Driver135i` or a `Driver8200i` (for the 8300i too) when it finds one of those scanners, so the
   editor calls the same names. The 8200i and 8300i do not use `sequences/`: their scan is in `model8200i/`, built on
   `chip/`.

`trials/` is off to the side: of the program, only the command line uses it (tests import it too).

## Files

| File | What it does and who uses it |
|---|---|
| `driver.py` | The calls a program makes (`connect`, `start`, `load`, `scan`, `quit`...): checks state, runs the sequence, returns data. Used by the editor and the command line. |
| `models.py` | The models, their settings, `PROVEN` and `step_allowed`: the gate for anything sent to a model other than the 135. |

### `chip/`

| File | What it does and who uses it |
|---|---|
| `afe.py` | Works out gain and offset codes of the analog front end (AFE) from measured levels. Sends nothing. |
| `init.py` | The start-up register transfers that move nothing (`optiscan init`); its write helpers are used elsewhere. |
| `motor_tables.py` | Motor step-period tables: the captured ones and the vendor's formula that makes them. |
| `moves.py` | The step size (the vendor's half steps, or eighth steps) and the top speed (80 or 100 % of the motor curve) of fast holder moves. |
| `sequence.py` | What sequences share: compare replies with the recordings, start the motor with time limits, stop it. |
| `session.py` | Every transfer of a scan after the holder load, as functions of the measured values; the 135i's values too. |
| `shading.py` | The shading table (dark and gain for every sample of a line) as it is computed and uploaded. |
| `tables.py` | The 135's register tables, taken from the vendor's settings file. |
| `usbio.py` | The USB transport. Refuses motor and scan starts unless the caller allows them, flash requests, and unproven steps. |

### `sequences/`

| File | What it does and who uses it |
|---|---|
| `start.py` | The cold start of a scanner just switched on; the 135i's starts; the move that brings the holder an inch out. |
| `load.py` | Waits for the holder to be pushed in and draws it in; the 135i's loads. |
| `calibrate.py` | The front-end calibration: five single-line scans with the motor's power off. |
| `scan.py` | A whole scan: calibration, dark and white lines, the pass over the holder, the return. |
| `quit.py` | The move when the program quits (holder out, standby), and the eject, which leaves out the standby. |
| `framescan.py` | Our own scan frame by frame: a move to each frame, its own exposure, passes in either direction. Also used by the 135i. |
| `widescan.py` | Our own pass reading both sensor rows (10368 pixels a line), shaded later by `picture/wide.py`. |

### `model135i/`

| File | What it does and who uses it |
|---|---|
| `of135i.py` | The 135i's state from reads alone, its steps, their gate and log. Used by the command line, `driver135i.py` and the Scanner Tester. |
| `driver135i.py` | The editor's driver for a 135i: the calls of `driver.py`, with a preview and frames scanned as on the 135. |
| `strip135i.py` | A whole round of preview and frames as one command, for the [Scanner Tester](../../tools/tester/README.md). |
| `toggle.py` | The vendor's infrared scan: one pass that takes infrared and colour lines in turn. |

### `model8200i/`

| File | What it does and who uses it |
|---|---|
| `of8200i.py` | What a scan of an 8200i or 8300i sends, as functions of the measured values, with a profile for each. |
| `driver8200i.py` | Sends it: state check, gate, log, time limits and stops. Used by the command line, the editor and the Scanner Tester. |
| `editor8200i.py` | The editor's driver: one frame where the holder stands, its colour rows aligned, infrared as a second pass. |

### `trials/`

Measurements run by hand, `python -m optiscan <name>`. None is a vendor sequence. Where a trial leaves lines to be
read, its reader is in `tools/trials/` ([tools](../../tools/README.md)).

| File | What it does and who uses it |
|---|---|
| `backtest.py` | A pass with the holder moving backwards over lines just read forwards. |
| `frametest.py` | The same part of a frame scanned at several exposures. |
| `movetest.py` | The load's first move at another top speed, to see where the motor loses steps. |
| `speedtest.py` | The same lines at both sensor speeds, to compare resolution across. |
| `steptest.py` | One short move in half, quarter or eighth steps. |
| `sweep.py` | Open light at several gain codes and line periods, motor power off. |

## What a sequence is

A sequence is a fixed run of USB transfers with the pauses and checks between them. Where it is the vendor's (start,
load, calibrate, scan, quit), it can send what the vendor's program was recorded to send, less its flash requests, and
the tests replay the recording against it: [`tests/`](../../tests/README.md), the logs in
[`captures/`](../../captures/README.md) (the author's 135) and [`recordings/`](../../recordings/README.md) (owners'
scanners). The commands for a 135 use motor steps, speeds, levels and an exposure of our own unless told otherwise
([driver.md](../../docs/driver.md)).

`framescan.py`, `widescan.py` and the trials are our own combinations of those parts; no recording shows them, so their
tests use a made-up scanner, and the [protocol notes](../../docs/protocol.md) say what has run on a real one. The
8200i's scan is written from recordings of VueScan, not of Plustek's program, and the 8300i's from an owner's logs of
another open driver ([notes](../../docs/protocol/opticfilm-8200i.md)).

## Before you change what is sent

- Read ["Safety"](../../docs/protocol/session.md#safety) in the protocol notes. A wrong move can drive the holder
  against the end of its travel, and start-up registers sent to a scanner already started can run the motor.
- Look at `models.PROVEN` and `models.step_allowed`. A new sequence for a 135i, 8200i or 8300i is a step in
  `models.STEPS`; until it has run on an owner's scanner and is in `PROVEN`, it is sent only when the environment
  variable `OPTISCAN_TRIAL` names it (a trial build of the application sets that itself).
- Cover the change with a test against a recording; where there is none, against a made-up scanner, and say so.
- Send nothing from a state that has not been checked: read first, and refuse on anything unexpected.
- Do not try it on a scanner without its owner agreeing to that very step.
