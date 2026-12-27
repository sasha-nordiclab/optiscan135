"""What the vendor driver does when the application quits after a scan, step
for step: lamp off, the sensor block, one holder move of 3090 steps with
BACKSCAN set, standby.

Written from the two recordings of a scan; tests/driver/test_quit.py replays both,
reads and pauses included. The move is the driver's `HolderHomeCarriage`, the
same as the start-up move of optiscan/plustek/sequences/start.py, with the step count and the table
the driver has after a scan. It follows a whole scan (optiscan/plustek/sequences/scan.py);
`after_scan_problem` checks that. The eject (no standby) may also follow the
load (`after_load_problem`), as the vendor's eject button. The three
clear-halt requests the vendor sends last are left out.

The move is made in the step of optiscan/plustek/chip/moves.py (half steps as recorded, eighth
steps in the commands; `--half-step-moves`).

Run on the scanner once, 2026-12-07: the move took 0.915 s and brought the
holder out to the slot (docs/protocol.md,
"Quit after a scan"). It leaves the chip initialised (reg 0x31 = 77), so
the cold start cannot follow without the scanner being switched off and on.
"""

from __future__ import annotations

import time

from optiscan.plustek.chip import motor_tables, moves, session
from optiscan.plustek.chip.sequence import (
    FEEDFSH,
    HOME_SENSOR,
    LAMP,
    LOADER,
    MOTORENB,
    PAUSE_AFTER_STOP,
    REG31,
    REG32_135I_KEPT,
    REG32_135I_NO_HOLDER,
    REG_STATUS,
    SCANFSH,
    STANDBY,
    STATUS_IDLE,
    TABLE_ADDRESSES,
    Aborted,
    Sequence,
    differences,
    unit_variants,
)

from .load import REG32_135I_SCANS, REG32_135I_WARM
from .scan import STATUS_BACK, STATUS_BACK_ANY_CUT, STATUS_BACK_AT_ONCE, STATUS_BACK_CUT

STEPS = 3090
MOVE_SECONDS = 0.92       # in the recordings
TIME_LIMIT_SECONDS = 2.0
REG32 = 0x9D  # what reg 0x32 reads after a scan

# State a whole scan leaves, read on the scanner 2026-12-07 and the same in
# both recordings where the vendor read it.
AFTER_SCAN_REGS = (0x01, 0x02, 0x03, 0x09, 0x31, 0x32, 0x33, 0x100, 0x101)
AFTER_SCAN = (0x22, 0x30, 0x20, 0x00, REG31, REG32, 0x0E, 0xF0, STATUS_BACK)


# What a pass ended early may leave once the chip has brought the holder home (seen once on the scanner, 2026-12-09,
# read before the registers that follow a holder return were written): reg 0x33 = 2e for 0e, and the status without
# its "scan finished" bit. Either is taken, alone or together.
AFTER_CUT_SCAN = {0x33: (0x2E,), 0x101: (STATUS_BACK_CUT, STATUS_BACK_AT_ONCE)}


# State the holder load leaves (optiscan/plustek/sequences/load.py, read on the scanner 2026-12-07 and 2026-12-10 23:17), in the order of
# AFTER_SCAN_REGS: as after a scan but for reg 0x02 (the load's 1c), the lamp register (00) and the status (no
# feed-finished bit). The vendor's eject button makes its move from there too ("Interrupt bytes and the eject").
AFTER_LOAD = (0x22, 0x1C, 0x00, 0x00, REG31, REG32, 0x0E, 0xF0, STATUS_IDLE)


def _released(state: tuple) -> tuple:
    """`state` (the values of AFTER_SCAN_REGS) with reg 0x31 as if the Eject button were let go: a held button clears
    two bits of it (start.BUTTON_BITS), and the editor ejects on that button's byte while it is still held."""
    from .start import BUTTON_BITS
    i = AFTER_SCAN_REGS.index(0x31)
    return (*state[:i], REG31, *state[i + 1:]) if state[i] | BUTTON_BITS == REG31 else state


def after_load_problem(state: tuple) -> str | None:
    """Reason not to eject, or None if `state` (the values of AFTER_SCAN_REGS) is what the holder load leaves. The
    button bits of reg 0x31 are let through."""
    state = _released(state)
    if state[-1] & MOTORENB:
        return "the motor is running (reg 0x101 bit 0)"
    differ = differences(AFTER_SCAN_REGS, state, AFTER_LOAD)
    return "the scanner is not as the holder load leaves it: " + differ if differ else None


def after_scan_problem(state: tuple) -> str | None:
    """Reason not to start, or None if `state` (the values of AFTER_SCAN_REGS)
    is what a whole scan leaves, or a pass ended early. The button bits of reg 0x31 are let through: the standby
    quit refuses a held button itself (Driver.quit), the eject reads it as it is."""
    state = _released(state)
    if state[-1] & MOTORENB:
        return "the motor is running (reg 0x101 bit 0)"
    differ = differences(AFTER_SCAN_REGS, state, AFTER_SCAN, AFTER_CUT_SCAN)
    return "the scanner is not as a whole scan leaves it: " + differ if differ else None


class Quit(Sequence):
    """`standby` False: the eject (see `eject`): the same writes and move, the standby bit of reg 0x31 left alone."""

    def __init__(self, io, sleep=time.sleep, clock=time.monotonic, standby: bool = True, after_load: bool = False):
        super().__init__(io, sleep, clock)
        self.move_seconds: float | None = None
        self.standby = standby
        self.after_load = after_load  # from the state the holder load leaves (after_load_problem), not a scan's

    def steps(self) -> dict:
        back = (STATUS_IDLE,) if self.after_load else STATUS_BACK_ANY_CUT  # the others after a pass ended early
        self.where = "lamp off"
        self.write((0x03, 0x00))
        self.write((0x03, 0x00))
        if self.standby:
            self.set_bit(STANDBY, False, REG31)
        else:  # read as the standby write reads it, nothing written; the Eject button may still be held
            from .start import BUTTON_BITS
            self.expect(0x31, *sorted({REG31 & ~bits for bits in (0, BUTTON_BITS & 0x40, BUTTON_BITS & 0x04, BUTTON_BITS)}))
        self.where = "sensors"
        self.expect(REG_STATUS, *back)
        self.set_bit(HOME_SENSOR, False, REG32)
        self.expect(REG_STATUS, *back)
        self.write((0x36, 0xFC))
        self.write((0x33, 0x8E))
        self.set_bit(HOME_SENSOR, True, REG32)
        self.expect(REG_STATUS, *back)
        self._move()
        if self.standby:
            self.set_bit(STANDBY, False, REG31 & ~STANDBY[1])
        return {"move_seconds": self.move_seconds, "status": self.status}

    def _move(self) -> None:
        self.where = "quit move"
        table = moves.table(400)
        self.write((0x09, 0x08))
        moves.prepare(self)
        self.write((0x02, 0x18), *moves.ramp(), *moves.feed(STEPS))
        for address in TABLE_ADDRESSES:
            self.upload(address, table)

        def watch(status: int, seconds: float) -> str | None:
            if not status & LOADER:
                return "the loader sensor bit dropped; in the recordings it stays set"
            return None

        status, self.move_seconds = self.run_motor(TIME_LIMIT_SECONDS, watch)
        if not status & FEEDFSH:
            self.stop()
            raise Aborted("quit move: the motor stopped before the feed was finished")
        self.sleep(PAUSE_AFTER_STOP)
        self.write((0x09, 0x00))


# ---- the OpticFilm 135i ----
PAUSE_135I_BEFORE_STANDBY = 0.85  # after the quit move, in all three recordings of one


class Quit135i(Quit):
    """What the vendor's driver sent a 135i when the program was closed with no scan made (two recordings of one
    owner's scanner; tests/models/test_135i.py): the 135's quit with the 135i's reads of reg 0x32 and its fast table, the
    registers of the move in another order.

    `holder` True: after `load.Load135i`, the holder moved 3090 half steps out (0.89 s in the recording), then
    standby. False: after the cold start with no holder ever pushed in: the same writes without the move. The quit
    `after_scan`: after a whole scan (scan.Scan), the holder back at home (two recordings): reg 0x101 reads f8
    all the way, reg 0x32 reads 95 with the scan's bits (8d after 600 dpi, 15 after 7200: a recording of each), the
    move has the short register line of the 135's quit and the fast table of the scan clock. `cut`: that scan was
    stopped in its pass (three recordings more, one at 600 dpi): reg 0x101 reads e8 where it reads f8 after a whole
    one, the rest is the same. `loaded_again` with it: the holder was ejected after that scan and loaded again
    (load.Reload135i), so the move is made on the scan's clock too, but reg 0x101 reads d8 (c8 after a stopped scan),
    as after any load. On no recording: the programs scan what they load.

    `standby` False: the eject, as the vendor's program made it when the Eject button of the scanner was pressed
    (one recording, 0.5 s after the byte 44): the sensors and the move of the quit, without the lamp-off writes
    before them and the standby after them; the program then waits for the next holder. In that recording the
    lamp was on (reg 0x101 = dc) and the register line of the move carried `EXPB` of an earlier scan (regs
    0x91-0x92 = 2a f8); here the line is the quit's, and the status is taken with the lamp on or off.

    `at_slot`: after the start of a scanner the program had closed on with the holder at the slot, nothing loaded (two
    recordings, of two units): the quit of a loaded holder, move and all, from reg 0x101 = f8 and reg 0x32 = 1f.

    `ejected`: after the eject of an open session (`standby` False), the holder at the slot or taken out: the sensors
    and the standby without a move, since the holder is out already. The state is then the one a start is on record
    from. Put together from the recorded quits (the one with no holder has no move); never run. `cut` with it: a scan
    of the session was stopped, and reg 0x101 reads e8, or e0 with the holder taken out.

    Reg 0x32 is written back as it is read, with the bits a session leaves set (sequence.REG32_135I_KEPT: 1b with no
    holder, 1d after a warm load) and the third unit's bit for no holder (its quit reads 43, then 45). No recording has
    a quit from 1b or from a warm load's 1d with reg 0x101 = d8: the program does the same whatever these bits are."""

    def __init__(self, io, sleep=time.sleep, clock=time.monotonic, holder: bool = True, after_scan: bool = False,
                 standby: bool = True, cut: bool = False, at_slot: bool = False, ejected: bool = False,
                 loaded_again: bool = False):
        super().__init__(io, sleep, clock)
        if ejected and (after_scan or at_slot or not standby):
            raise ValueError("after an eject only the quit without a move is written")
        if cut and not (after_scan or ejected):
            raise ValueError("only a scan is cut")
        if loaded_again and not after_scan:
            raise ValueError("without a scan before it a load is the ordinary one")
        if after_scan and not holder:
            raise ValueError("a scan leaves a holder in the scanner")
        if not standby and not holder:
            raise ValueError("there is no holder to eject")
        if at_slot and (after_scan or not holder or not standby):
            raise ValueError("a holder at the slot, nothing loaded: only the quit is on record")
        self.holder, self.after_scan, self.to_standby, self.cut, self.at_slot = holder, after_scan, standby, cut, at_slot
        self.ejected, self.loaded_again = ejected, loaded_again

    def steps(self) -> dict:
        from .start import PINS_135I, STATUS_NO_HOLDER
        idle = STATUS_IDLE if self.holder else STATUS_NO_HOLDER
        reg31, reg32 = PINS_135I[self.holder]
        selected = reg32 & ~HOME_SENSOR[1]  # reg 0x32 as the load leaves it: the home sensor selected
        kept = (0, REG32_135I_KEPT)
        if self.holder:
            low = high = tuple(selected | k for k in kept)
        else:
            low, high = (tuple(v | k | b for k in kept for b in (0, REG32_135I_NO_HOLDER)) for v in (reg32, 0x05))
        if self.at_slot:
            idle, low, high = STATUS_IDLE | FEEDFSH, REG32_135I_WARM, REG32_135I_WARM & ~HOME_SENSOR[1]
        at_home = STATUS_IDLE | FEEDFSH if self.ejected else STATUS_IDLE
        if self.ejected:
            idle = (STATUS_IDLE if self.holder else STATUS_NO_HOLDER) | FEEDFSH
            if self.cut:
                idle, at_home = idle & ~SCANFSH, at_home & ~SCANFSH
            low = high = tuple(sorted({(v | k) & ~b & ~u for v in (REG32_135I_WARM, REG32_135I_WARM & ~HOME_SENSOR[1])
                                       for k in (0, 0x80) for b in (0, REG32_135I_KEPT) for u in (0, 0x04)}))
        if self.after_scan:
            idle, low, high = STATUS_BACK_CUT if self.cut else STATUS_BACK, REG32_135I_SCANS, REG32_135I_SCANS
            if self.loaded_again:
                idle &= ~FEEDFSH
        if self.to_standby:
            self.where = "lamp off"
            self.write((0x03, 0x00))
            self.write((0x03, 0x00))
            self.set_bit(STANDBY, False, unit_variants(0x31, reg31))
            lit = ()
        else:
            lit = (idle | LAMP,)
        self.where = "sensors"
        if self.to_standby:
            self.expect(REG_STATUS, idle)
        self.set_bit(HOME_SENSOR, False, low)
        home = idle if self.after_scan or self.at_slot else at_home
        self.expect(REG_STATUS, home, *lit)  # the home sensor: set with a holder at home and with none
        self.write((0x36, 0xFC))
        self.write((0x33, 0x8E))
        self.set_bit(HOME_SENSOR, True, high)
        self.expect(REG_STATUS, idle, *lit)
        moving = self.holder and not self.ejected
        if moving:
            self._move()
        if self.to_standby:
            if moving:
                self.sleep(PAUSE_135I_BEFORE_STANDBY)
            self.set_bit(STANDBY, False, unit_variants(0x31, reg31 & ~STANDBY[1]))
        return {"move_seconds": self.move_seconds, "status": self.status}

    def _move(self) -> None:
        self.where = "quit move"
        table = motor_tables.pack(self.profile.start_table)
        self.write((0x09, 0x08))
        feed = (0x3D, STEPS >> 16), (0x3E, STEPS >> 8 & 0xFF), (0x3F, STEPS & 0xFF)
        if self.after_scan:
            table = motor_tables.pack(session.shape(self.model).fast_table)
            self.write((0x02, 0x18), (0xAE, 0x00), (0xAF, 0xFF), *feed)
        else:
            self.write(
                (0x1C, 0x00), (0x02, 0x18), *feed,
                (0x7D, 0x00), (0x7E, 0x75), (0x7F, 0x30), (0x8A, 0x00), (0x8B, 0x00), (0x8C, 0x00), (0x8D, 0x00),
                (0x8E, 0x00), (0x8F, 0x00), (0x90, 0x00), (0x91, 0x00), (0x92, 0x00), (0xAE, 0x00), (0xAF, 0xFF),
            )
        for address in TABLE_ADDRESSES:
            self.upload(address, table)

        def watch(status: int, seconds: float) -> str | None:
            if not status & LOADER:
                return "the loader sensor bit dropped; in the recording it stays set"
            return None

        status, self.move_seconds = self.run_motor(TIME_LIMIT_SECONDS, watch)
        if not status & FEEDFSH:
            self.stop()
            raise Aborted("quit move: the motor stopped before the feed was finished")
        self.sleep(PAUSE_AFTER_STOP)
        self.write((0x09, 0x00))


def quit(io, sleep=time.sleep, clock=time.monotonic) -> dict:
    return Quit(io, sleep, clock).run()


def eject(io, sleep=time.sleep, clock=time.monotonic, after_load: bool = False) -> dict:
    """The quit without the standby: what the vendor driver's eject does inside a session (docs/protocol.md,
    "Interrupt bytes and the eject": the same half inch out with BACKSCAN, no standby, nothing initialised again;
    the driver goes on waiting for the next holder and loads it the same way). The chip stays out of standby
    (reg 0x31 = f7), so optiscan/plustek/sequences/load.py can load the next holder without the scanner being switched off and on
    (`load.after_eject_problem`). Written 2026-12-10. The eject itself has run on the scanner (2026-12-10: about 1 s,
    reg 0x31 stayed f7); the load that follows it is not settled (docs/protocol.md, "The eject without the standby, and
    the next holder loaded")."""
    return Quit(io, sleep, clock, standby=False, after_load=after_load).run()
