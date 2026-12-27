"""The vendor driver's cold start, step for step.

What Plustek's application does when it opens a scanner that was just switched
on, in the same order and with the same pauses (four USB traces: captures/
2026-12-06-usbtrace-3600, 2026-12-07-full-strip-3600, 2026-12-07-relaunch/
1-holder and 2026-12-07-no-holder-start; tests/driver/test_start.py replays all four):

1. start-up registers, front end; status read
2. start-up registers again; lamp off, front end again
3. standby bit pulsed, both loader sensors read
4. with a holder at the slot: the start-up move, 6690 motor steps
5. back to idle

Without a holder the vendor makes no move, and neither does this.

The move is made in the step of optiscan/plustek/chip/moves.py: the vendor's half steps in the
replays, eighth steps in the commands (`--half-step-moves` gives the vendor's).

Left out: the vendor's SPI flash requests (wValue 0x8b: an identification read
in steps 1, 2 and 5, a read of six blocks in step 2). The pauses they sit in are
kept. The vendor also listens on the interrupt endpoint from a second thread;
that is not part of this sequence.

Every reply is compared with what the scanner answered in the traces. On the
first different reply the sequence stops and writes nothing more, except a motor
stop if the motor bit is set.

Both branches have run on the scanner (2026-12-07): without a holder nothing
moved, with one the move took 1.666 s, and the state afterwards was the one the
vendor leaves. The motor stop sent on an abort was tested in that move the same
day. Never send the start to a scanner that is already initialised (docs/protocol.md, "Safety"); `cold_state_problem` checks that.

A holder left deeper than the load puts it (a pass cut short by the power
button) reads d0 instead of d8 with the home sensor selected. The vendor
driver does not look at that read: the loader sensor is its only condition
for the start-up move (`CScanApi::Register`). So this goes on too, and the
move brings the holder an inch outwards; `beyond_home` in the result says it
happened. That is how `python -m optiscan eject` gets a holder out. Not in a
recording; on the scanner 2026-12-07 the start stopped at this read, before
this was let through.
"""

from __future__ import annotations

import time

from optiscan.plustek import models
from optiscan.plustek.chip import motor_tables, moves
from optiscan.plustek.chip.sequence import (  # noqa: F401  (re-exported: tests and __main__ use them from here)
    BEFORE_ANY_WRITE,
    BREQUEST,
    BUFEMPTY,
    FEEDFSH,
    HOME_SENSOR,
    LOADER,
    LOADER_INTERRUPT,
    MOTORENB,
    PAUSE_AFTER_STOP,
    PWRBIT,
    REG32_135I_KEPT,
    REG_STATUS,
    SCANFSH,
    STANDBY,
    START,
    TABLE_ADDRESSES,
    Aborted,
    Bulk,
    Sequence,
    Write,
    emergency_stop,
    same_unit,
    unit_variants,
)
from optiscan.plustek.chip.tables import BASE_REGS, EXT_REGS

STATUS_HOLDER = PWRBIT | BUFEMPTY | SCANFSH | LOADER  # 0xd8
STATUS_NO_HOLDER = PWRBIT | BUFEMPTY | SCANFSH        # 0xd0

# What reg 0x31 and 0x32 read back in the traces, with and without a holder.
PINS = {True: (0xF7, 0x9F), False: (0xFF, 0x9B)}

FEED_STEPS = 6690
VENDOR_MOVE_SECONDS = 1.667
TIME_LIMIT_SECONDS = 3.0

# Pauses, seconds. Measured between the transfers around them in the traces.
PAUSE_AFTER_OPEN = 0.100       # USBInterfaceOpen to the first transfer
PAUSE_AFTER_RESET = 0.103      # 100 ms and the flash identification read
PAUSE_AFTER_FRONT_END = 0.053
PAUSE_BETWEEN_PASSES = 0.100
PAUSE_FLASH_READ = 0.013       # the vendor reads six flash blocks here
PAUSE_STANDBY = 0.011


def cold_state_problem(gpio: int, reg01: int, reg03: int, reg101: int) -> str | None:
    """Reason not to send the cold start, or None right after power-on.

    Power-on state, read on this scanner: gpio 00, reg 0x01 = 00, reg 0x03 = 8f,
    reg 0x101 = 48 with a holder at the slot and 40 without. gpio 01 with the
    same registers is a byte waiting on the interrupt endpoint (seen 2026-12-07
    after power-on with the holder left loaded); it is let through. The start-up
    registers sent to a scanner in any other state can run the motor on their
    own; the vendor application has the same fault.
    """
    if reg101 & MOTORENB:
        return "the motor is running (reg 0x101 bit 0)"
    state = (reg01, reg03, reg101 & ~LOADER)
    if gpio not in (0x00, 0x01) or state != (0x00, 0x8F, 0x40):
        return (
            "the scanner is not in its power-on state (gpio %02x, reg 0x01 = %02x, "
            "0x03 = %02x, 0x101 = %02x); switch it off and on first"
            % (gpio, reg01, reg03, reg101)
        )
    return None


IDLE_MOTOR_REGS = (
    (0x02, 0x58), (0x3D, 0x00), (0x3E, 0x00), (0x3F, 0x01), (0x7D, 0x00),
    (0x7E, 0x75), (0x7F, 0x30), (0x1C, 0x00), (0x8A, 0x00), (0x8B, 0x00),
    (0x8C, 0x00), (0x8D, 0x00), (0x8E, 0x00), (0x8F, 0x00), (0x90, 0x00),
    (0x91, 0x00), (0x92, 0x00),
)


class ColdStart(Sequence):
    def __init__(self, io, sleep=time.sleep, clock=time.monotonic):
        super().__init__(io, sleep, clock)
        self.holder: bool | None = None
        self.beyond_home = False  # the holder is deeper in than the home sensor
        self.move_seconds: float | None = None

    def steps(self) -> dict:
        self._registers_first_pass()
        self._registers_second_pass()
        self._sensors()
        if self.holder:
            self._startup_move()
        self._to_idle()
        return {"holder": self.holder, "beyond_home": self.beyond_home,
                "move_seconds": self.move_seconds, "status": self.status}

    def _registers_first_pass(self) -> None:
        self.where = BEFORE_ANY_WRITE
        if self.io.read_gpio(BREQUEST) not in (0x00, 0x01):  # 01: an interrupt byte waits
            raise Aborted(BEFORE_ANY_WRITE + ": gpio is not 00 or 01")
        self.expect(0x03, 0x8F)
        self.expect(0x03, 0x8F)
        self.where = "first register pass"
        self.write((0x0E, 0x00))
        self.write(*BASE_REGS, *EXT_REGS)
        self.end_access()
        self.sleep(PAUSE_AFTER_RESET)
        self.write((0x0A, 0x48))
        self.front_end()
        self.sleep(PAUSE_AFTER_FRONT_END)
        status = self.expect(REG_STATUS, STATUS_HOLDER, STATUS_NO_HOLDER)
        self.holder = bool(status & LOADER)
        self.idle_status = status
        self.sleep(PAUSE_BETWEEN_PASSES)

    def _registers_second_pass(self) -> None:
        self.where = "second register pass"
        self.write(*BASE_REGS, *EXT_REGS)
        self.end_access()
        self.sleep(PAUSE_FLASH_READ)
        self.expect(REG_STATUS, self.idle_status)
        self.expect(REG_STATUS, self.idle_status)
        self.write((0x03, 0x00))  # lamp off
        self.front_end()
        self.buffer_state()

    def _sensors(self) -> None:
        self.where = "sensors"
        reg31, reg32 = PINS[self.holder]
        # standby bit low for 10 ms
        self.set_bit(STANDBY, False, reg31)
        self.sleep(PAUSE_STANDBY)
        self.set_bit(STANDBY, True, reg31 & ~STANDBY[1])
        # home sensor: with this bit low, reg 0x101 bit 3 is set with or without a holder
        self.set_bit(HOME_SENSOR, False, reg32)
        # clear only with a holder deeper in than the load leaves it; bit 2 of
        # reg 0x32 follows the sensor (99 for 9d, read on the scanner)
        at_home = (STATUS_HOLDER, STATUS_NO_HOLDER) if self.holder else (STATUS_HOLDER,)
        self.beyond_home = self.expect(REG_STATUS, *at_home) == STATUS_NO_HOLDER
        self.write((0x36, 0xFC))
        self.write((0x33, 0x8E))
        # loader sensor: bit 3 now says whether a holder is at the slot
        self.set_bit(HOME_SENSOR, True, 0x99 if self.beyond_home else 0x9D)
        self.expect(REG_STATUS, self.idle_status)

    def _startup_move(self) -> None:
        self.where = "start-up move"
        table = moves.table(250)
        self.write((0x09, 0x08))
        moves.prepare(self)
        self.write((0x02, 0x18), *moves.ramp(), *moves.feed(FEED_STEPS))
        for address in TABLE_ADDRESSES:
            self.upload(address, table)
        status, self.move_seconds = self.run_motor(TIME_LIMIT_SECONDS)
        if not status & FEEDFSH:
            self.stop()
            raise Aborted("start-up move: the motor stopped before the feed was finished")
        self.sleep(PAUSE_AFTER_STOP)
        self.write((0x09, 0x00))

    def _to_idle(self) -> None:
        self.where = "back to idle"
        reg31, reg32 = PINS[self.holder]
        self.set_bit(LOADER_INTERRUPT, True, reg32)
        self.expect(0x03, 0x00)
        if self.holder:  # after the move: motor registers back to their idle values
            self.write(*IDLE_MOTOR_REGS)
        self.end_access()
        self.buffer_state()
        self.expect(REG_STATUS, self.idle_status)
        self.write((0x03, 0x00))
        self.set_bit(STANDBY, True, reg31)


# ---- the OpticFilm 135i ----
# Power-on state of a 135i without a holder, as the vendor's driver read it before its first write in two recordings
# (2026-12-17 and 2026-12-18, the same scanner): gpio 00, reg 0x37 = 15, reg 0x101 = 40. With a holder in the slot 48
# (the second unit, 2026-12-17). A third unit reads 14 and d0 with none (2026-12-20). Regs 0x01 and 0x03, which
# the 135's check reads, are on no recording of a 135i; read by us, 0x01 = 00 (of135i.NEVER_STARTED).
COLD_135I = {0x37: 0x15, REG_STATUS: 0x40}
PAUSE_135I_AFTER_GPIO = 0.052     # between the gpio read and the two register reads
PAUSE_135I_BEFORE_WRITES = 0.849  # the vendor's gap between those reads and the first write (0.846 to 0.849 s)
PAUSE_135I_AFTER_RESET = 0.038    # its flash reads sit here
# What regs 0x31 and 0x32 read on a 135i from power-on (the 135: bits 7, 4 and 3 of reg 0x32 set as well).
PINS_135I = {False: (0xFF, 0x03), True: (0xF7, 0x07)}


# Reg 0x37 of a 135i: 15 from power-on; bits 5, 6 and 7 stay set after scans (35 after a plain scan, 95 and b5 after
# an infrared one, 74 and 75 on two other units) until the power goes. The vendor's program writes the register back
# as it read it.
REG37_135I_KEPT = 0xE0
# A 135i the vendor's program has closed on (quit.Quit135i): reg 0x101 = f8 with the holder left at the slot
# (seven recordings start there), d0 with none (one), and regs 0x31 and 0x32 read with the bits a session set.
# With none it also reads f0 or e0 (the holder taken out after it came out: a third unit, 2026-12-20, five starts of
# QuickScan Plus on the Mac and two more that moved home first; the second unit's starts on Windows likewise), and reg
# 0x32 reads 1b and 1d there where d0 gives 03 and 05: the program writes the same either way.
WARM_135I = {True: STATUS_HOLDER | FEEDFSH, False: STATUS_NO_HOLDER}
WARM_135I_NO_HOLDER = (STATUS_NO_HOLDER, STATUS_NO_HOLDER | FEEDFSH, STATUS_NO_HOLDER & ~SCANFSH | FEEDFSH)  # d0, f0, e0
# With a holder at the slot of a closed scanner reg 0x101 reads two more values (the first owner's unit, 2026-12-21):
# d8 when the holder was taken out and put back (reg 0x32 = 07), e8 after the quit that follows a stopped scan. A
# loaded holder of an open session reads d8 as well, so these need the standby bit of reg 0x31 low, as the quit leaves
# it. The start from them is the one from f8; it has not run from either.
WARM_135I_HOLDER_ASLEEP = (STATUS_HOLDER, STATUS_HOLDER & ~SCANFSH | FEEDFSH)
STANDBY_135I_HOLDER = 0x77
PINS_135I_WARM = {False: (0xFF, 0x03), True: (0xF7, 0x1F)}
HOME_MOVE_STEPS = 0x011742  # the vendor's feed of the move home, longer than the whole travel
HOME_MOVE_SECONDS = 20.0    # the start-up move's speed over HOME_MOVE_STEPS is 17 s


def start_kind_135i(gpio: int, reg37: int, reg101: int, reg31: int | None = None) -> str:
    """Which start of a 135i this state is for: "cold" (power-on, no holder), "warm" (closed by the program, no
    holder), "warm, holder" (closed with the holder at the slot: the start-up move follows). Anything else raises
    ValueError with the reason. `reg31`: reg 0x31, which tells a closed scanner in the two states of
    WARM_135I_HOLDER_ASLEEP from one in an open session; without it they are refused."""
    if reg101 & MOTORENB:
        raise ValueError("the motor is running (reg 0x101 bit 0)")
    if gpio not in (0x00, 0x01) or not same_unit(0x37, reg37 & ~REG37_135I_KEPT, COLD_135I[0x37]):
        raise ValueError("gpio %02x and reg 0x37 = %02x are on no recording of a start" % (gpio, reg37))
    if same_unit(0x37, reg37, COLD_135I[0x37]) and reg101 == COLD_135I[REG_STATUS]:
        return "cold"
    if reg101 == COLD_135I[REG_STATUS] | LOADER:
        raise ValueError("a holder is at the slot of a scanner just switched on: `out` brings it an inch out and "
                         "starts the scanner; or pull the holder out, start, then push it in")
    if reg101 == WARM_135I[True]:
        return "warm, holder"
    if reg101 in WARM_135I_NO_HOLDER:
        return "warm"
    if reg101 in WARM_135I_HOLDER_ASLEEP and reg31 is not None and same_unit(0x31, reg31, STANDBY_135I_HOLDER):
        return "warm, holder"
    raise ValueError("reg 0x101 = %02x (with reg 0x37 = %02x) is on no recording of a start; switch the scanner "
                     "off and on first" % (reg101, reg37))


class ColdStart135i(ColdStart):
    """The start of a 135i as QuickScan Plus 2.8.8.1 and 2.8.8.2 made it (the recordings of one owner's scanner;
    tests/models/test_135i.py replays them): the start-up table once, not twice, no reset write (reg 0x0e) before it,
    reg 0x37 written as it was read, reg 0x13 = 0d.

    From power-on with no holder (three recordings) and from a scanner the program had closed on with no holder
    (one): no move. The holder is pushed in afterwards and loaded by `load.Load135i`.

    From a scanner the program had closed on with the holder at the slot (seven recordings, reg 0x101 = f8): the
    start-up move of 6690 half steps (1.60 s) with the fast table of the start-up clock; reg 0x32 reads 1f and 1d
    there. The holder then waits to be pushed in, as on the 135. This is the vendor's start sent to a scanner that
    was not switched off, which the 135 must never get (docs/protocol.md, "Safety"); on the 135i it is what every
    opening of the program does.

    With a holder at the slot of a scanner just switched on it is refused: that start is BringOut135i.

    Both have run on an owner's scanner (2026-12-20 and 21), but not from WARM_135I_HOLDER_ASLEEP."""

    def steps(self) -> dict:
        self.where = BEFORE_ANY_WRITE
        gpio = self.io.read_gpio(BREQUEST)
        self.sleep(PAUSE_135I_AFTER_GPIO)
        reg37, reg101 = self.read(0x37), self.read(REG_STATUS)
        reg31 = self.read(0x31) if reg101 in WARM_135I_HOLDER_ASLEEP else None  # on no recording: these states alone
        try:
            self.kind = start_kind_135i(gpio, reg37, reg101, reg31)
        except ValueError as e:
            raise Aborted(f"{BEFORE_ANY_WRITE}: {e}") from e
        self.holder = self.kind == "warm, holder"
        self.idle_status = STATUS_HOLDER if self.holder else STATUS_NO_HOLDER
        self.sleep(PAUSE_135I_BEFORE_WRITES)
        self._to_the_sensors(reg37)
        reg31, reg32 = (PINS_135I_WARM if self.holder else PINS_135I)[self.holder]
        kept = (lambda v: (v, v | REG32_135I_KEPT)) if self.kind == "warm" else (lambda v: (v,))
        if self.holder:  # a holder put back after a session without one: the bits are clear until something moves
            kept = lambda v: (v, v & ~REG32_135I_KEPT)
        self.set_bit(STANDBY, False, unit_variants(0x31, reg31))
        self.set_bit(STANDBY, True, unit_variants(0x31, reg31 & ~STANDBY[1]))
        self.set_bit(HOME_SENSOR, False, kept(reg32))
        # the home sensor selected: the bit is set with no holder, unless what moves the holder stands away from home
        away = (STATUS_NO_HOLDER,) if self.kind == "warm" else ()
        if self.expect(REG_STATUS, STATUS_HOLDER, *away) == STATUS_NO_HOLDER:
            self._home_move()
        self.write((0x36, 0xFC))
        self.write((0x33, 0x8E))
        self.set_bit(HOME_SENSOR, True, kept(reg32 & ~HOME_SENSOR[1]) if self.holder else kept(0x05))
        self.expect(REG_STATUS, self.idle_status)
        if self.holder:
            self._startup_move()
        self.set_bit(LOADER_INTERRUPT, True, kept(reg32))
        return {"holder": self.holder, "kind": self.kind, "beyond_home": False, "move_seconds": self.move_seconds,
                "status": self.status}

    def _to_the_sensors(self, reg37: int) -> None:
        self.where = "start-up registers"
        self.write(*((reg, reg37 if reg == 0x37 else value) for reg, value in self.profile.base_regs), *self.profile.ext_regs)
        self.end_access()
        self.sleep(PAUSE_135I_AFTER_RESET)
        self.expect(REG_STATUS, self.idle_status)
        self.expect(REG_STATUS, self.idle_status)
        self.write((0x03, 0x00))  # lamp off
        self.front_end()
        self.buffer_state()
        self.where = "sensors"

    def _startup_move(self) -> None:
        self.where = "start-up move"
        table = motor_tables.pack(self.profile.start_table)
        self.write((0x09, 0x08))
        self.write((0x02, 0x18), (0xAE, 0x00), (0xAF, 0xFF),
                   (0x3D, FEED_STEPS >> 16), (0x3E, FEED_STEPS >> 8 & 0xFF), (0x3F, FEED_STEPS & 0xFF))
        for address in TABLE_ADDRESSES:
            self.upload(address, table)
        status, self.move_seconds = self.run_motor(TIME_LIMIT_SECONDS)
        if not status & FEEDFSH:
            self.stop()
            raise Aborted("start-up move: the motor stopped before the feed was finished")
        self.sleep(PAUSE_AFTER_STOP)
        self.write((0x09, 0x00))


    def _home_move(self) -> None:
        """Back to the home sensor, with no holder in: what QuickScan Plus did when a scan had been stopped before
        the program was closed (a third unit, 2026-12-20: two starts from reg 0x101 = f0 and e0; 0.23 s). The writes
        of the start-up move with reg 0x02 = 1c (backwards) in place of 18, no reg 0x09 around it, and a feed of
        HOME_MOVE_STEPS that the home sensor ends."""
        self.where = "move home"
        self.read(0x100)
        self.read(0x100)
        table = motor_tables.pack(self.profile.start_table)
        self.write((0x02, 0x1C), (0xAE, 0x00), (0xAF, 0xFF),
                   (0x3D, HOME_MOVE_STEPS >> 16), (0x3E, HOME_MOVE_STEPS >> 8 & 0xFF), (0x3F, HOME_MOVE_STEPS & 0xFF))
        for address in TABLE_ADDRESSES:
            self.upload(address, table)
        status, self.move_seconds = self.run_motor(HOME_MOVE_SECONDS)
        if status != STATUS_HOLDER:
            self.stop()
            raise Aborted("move home: the motor stopped with reg 0x101 = %02x, not at the home sensor" % status)
        self.sleep(PAUSE_AFTER_STOP)


class BringOut135i(ColdStart135i):
    """The start of a 135i that was switched on with a holder in it (reg 0x101 = 48), at the slot or left deep inside
    by a scan or a load that stopped on its way: the holder comes an inch out (FEED_STEPS). The writes of the start from
    power-on, then the start-up move of a start with the holder at the slot. VueScan's log of one such start has the
    same in the same order, the holder at the slot (the second owner's unit, 2026-12-17, "open" at 35.2 s;
    tests/models/test_135i_second.py says what differs); it reads f8 and reg 0x32 = 1f afterwards, as a warm start leaves
    them, and goes on with the warm load. Ours brought a holder out on an owner's scanner once (2026-12-21), and stopped
    after the move only because reg 0x32 read 1f. The vendor's driver makes that move whenever its loader sensor sees
    a holder (decompiled, `CScanApi::Register`), and a 135's holder comes out the same way (`python -m optiscan eject`).

    `again`: one inch more from the state this leaves (of135i.stage: "brought out"): the move alone."""

    def __init__(self, io, sleep=time.sleep, clock=time.monotonic, again: bool = False):
        super().__init__(io, sleep, clock)
        self.again = again

    def _pins(self, reg32: int) -> tuple:
        """What reg 0x32 may read for `reg32`: its bit 2 follows the sensors, and goes out for a holder deep inside;
        bits 3 and 4 are set once the motor has run (1f after the move on an owner's scanner, 2026-12-21)."""
        return tuple(v | k for v in (reg32, reg32 & ~0x04) for k in (0, REG32_135I_KEPT))

    def _bit(self, reg_mask: tuple, on: bool, *known: int) -> None:
        reg, mask = reg_mask
        value = self.expect(reg, *known)
        self.write((reg, value | mask if on else value & ~mask))

    def steps(self) -> dict:
        self.where = BEFORE_ANY_WRITE
        self.holder, self.idle_status, self.kind = True, STATUS_HOLDER, "brought out" if self.again else "cold, holder"
        reg31, reg32 = PINS_135I[True]
        if self.again:
            self.expect(0x31, *unit_variants(0x31, reg31))
            self.expect(0x32, *self._pins(reg32))
            self.expect(REG_STATUS, STATUS_HOLDER | FEEDFSH)
        else:
            gpio = self.io.read_gpio(BREQUEST)
            self.sleep(PAUSE_135I_AFTER_GPIO)
            reg37, reg101 = self.read(0x37), self.read(REG_STATUS)
            if gpio not in (0x00, 0x01) or not same_unit(0x37, reg37, COLD_135I[0x37]) or reg101 != COLD_135I[REG_STATUS] | LOADER:
                raise Aborted(BEFORE_ANY_WRITE + ": gpio %02x, reg 0x37 = %02x, 0x101 = %02x: not a scanner just switched "
                              "on with a holder in it" % (gpio, reg37, reg101))
            self.sleep(PAUSE_135I_BEFORE_WRITES)
            self._to_the_sensors(reg37)
            self._bit(STANDBY, False, *unit_variants(0x31, reg31))
            self._bit(STANDBY, True, *unit_variants(0x31, reg31 & ~STANDBY[1]))
            self._bit(HOME_SENSOR, False, *self._pins(reg32))
            self.beyond_home = self.expect(REG_STATUS, STATUS_HOLDER, STATUS_NO_HOLDER) == STATUS_NO_HOLDER
            self.write((0x36, 0xFC))
            self.write((0x33, 0x8E))
            self._bit(HOME_SENSOR, True, *self._pins(reg32 & ~HOME_SENSOR[1]))
            self.expect(REG_STATUS, STATUS_HOLDER)
        self._startup_move()
        self._bit(LOADER_INTERRUPT, True, *self._pins(reg32))
        return {"holder": bool(self.read(REG_STATUS) & LOADER), "kind": self.kind, "beyond_home": self.beyond_home,
                "move_seconds": self.move_seconds, "status": self.status}


def cold_start(io, sleep=time.sleep, clock=time.monotonic) -> dict:
    if getattr(io, "model", models.OF135) is models.OF135I:
        return ColdStart135i(io, sleep, clock).run()
    return ColdStart(io, sleep, clock).run()


# ---- the start-up move again, from the state the cold start leaves ----
# Reg 0x31 read b3 for f7 after a start while the Eject button was being pressed (2026-12-10 12:24, the app's reads
# between presses; byte 44 is that button on the interrupt endpoint): bits 6 and 2 low while it is held. A reading,
# not from the vendor's driver.
BUTTON_BITS = 0x44
OUT_MOVES_MOST = 12  # an inch each; a holder is about ten inches long


def held(reg31: int) -> bool:
    """Whether reg 0x31 says the Eject button is held now (see BUTTON_BITS)."""
    return not reg31 & BUTTON_BITS


def after_start_problem(state: tuple) -> str | None:
    """load.after_start_problem with the button bits of reg 0x31 let through: reason not to make the move, or None
    if `state` (the values of load.AFTER_START_REGS) is what the cold start with a holder leaves."""
    from . import load
    i = load.AFTER_START_REGS.index(0x31)
    if state[i] | BUTTON_BITS == load.AFTER_START[i]:
        state = (*state[:i], load.AFTER_START[i], *state[i + 1:])
    return load.after_start_problem(state)


class OutMove(ColdStart):
    """The start-up move again (FEED_STEPS outwards, BACKSCAN, the same table), then the motor registers back to
    what the cold start leaves, so that it can be made again. For a holder that the cold start brought an inch out
    of a place deeper than the home sensor (a pass that stopped on its way), instead of switching the scanner off
    and on for every inch. Not the vendor's: its driver makes this move once per power-on. `held` in the result:
    reg 0x31 after the move says the Eject button is held; `holder`: the loader sensor still sees the holder."""

    def steps(self) -> dict:
        from . import load
        self.where = BEFORE_ANY_WRITE
        reason = after_start_problem(tuple(self.read(reg) for reg in load.AFTER_START_REGS))
        if reason:
            raise Aborted(f"{BEFORE_ANY_WRITE}: {reason}")
        self.holder, self.idle_status = True, load.STATUS_IDLE
        self._startup_move()
        self.where = "back to idle"
        self.write(*IDLE_MOTOR_REGS)
        self.end_access()
        self.buffer_state()
        status = self.read(REG_STATUS)
        if status & MOTORENB:
            self.stop()
            raise Aborted(f"{self.where}: reg 0x101 is {status:02x}, the motor bit is set")
        return {"holder": bool(status & LOADER), "held": held(self.read(0x31)), "move_seconds": self.move_seconds,
                "status": status}


def out_move(io, sleep=time.sleep, clock=time.monotonic) -> dict:
    return OutMove(io, sleep, clock).run()
