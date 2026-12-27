"""What the vendor sequences in this driver share: transfers checked against
the recordings, the motor start with its limits, the motor stop.

`io` needs control_out, control_in, read_gpio and bulk_out as in
optiscan.plustek.chip.usbio.UsbIo; `sleep` and `clock` are replaceable for tests.
"""

from __future__ import annotations

import time
from typing import NamedTuple

import usb.core

from optiscan.plustek import models

from .init import write_afe, write_regs

BREQUEST = 0xA0  # the vendor macOS driver's bRequest

REG_STATUS = 0x101
PWRBIT, BUFEMPTY, FEEDFSH, SCANFSH, LOADER, LAMP, MOTORENB = 0x80, 0x40, 0x20, 0x10, 0x08, 0x04, 0x01
STATUS_IDLE = PWRBIT | BUFEMPTY | SCANFSH | LOADER  # 0xd8, the holder at the slot, the lamp off (0xdc with it on)
REG31 = 0xF7  # reg 0x31 with a holder in (after the load and after a scan)

# Pins of a 135i that are not the same on every unit (docs/protocol.md, "Pins that differ from one 135i to another"):
# reg 0x37 bit 0 (15 at power-on on two units, 14 on a third) and reg 0x31 bits 0 and 3 (ff with no holder and f7
# with one on the first unit; fe and f7 on the second; fe with and without on the third). A 135i's sequences take
# these bits as they read them, and what they write there is what was read (Sequence.set_bit), as the vendor's
# program does. Never applied to the 135.
UNIT_PINS = {0x31: 0x09, 0x37: 0x01}
# The bits of reg 0x32 of a 135i that a session leaves set until the power goes (start.WARM_135I_NO_HOLDER).
REG32_135I_KEPT = 0x18
# Bit 6 of reg 0x32: set on a third unit while no holder is at the slot, once its program has written reg 0x35 = bb.
REG32_135I_NO_HOLDER = 0x40


def unit_variants(reg: int, value: int) -> tuple:
    """`value` of reg `reg` with its UNIT_PINS either way: what a 135i may read for it."""
    pins = UNIT_PINS.get(reg, 0)
    return tuple(sorted({value & ~pins | p for p in range(256) if not p & ~pins}))


def same_unit(reg: int, got: int, recorded: int) -> bool:
    """Whether `got` is `recorded` but for UNIT_PINS of reg `reg` (a 135i)."""
    pins = UNIT_PINS.get(reg, 0)
    return got | pins == recorded | pins

# Register bits named in the vendor config (ScanInfoVID_07B3_PID_1422.plist).
STANDBY = (0x31, 0x80)           # StandbyReg "0x31,0x80"
HOME_SENSOR = (0x32, 0x02)       # LoaderHomeSensorReg "0x32,0x02,0"
LOADER_INTERRUPT = (0x32, 0x01)  # LoaderInterruptReg "0x32,0x01,1"

TABLE_ADDRESSES = (0x1000C000, 0x10010000)
NO_START_SECONDS = 0.5   # the motor bit must show up within this time
PAUSE_AFTER_STOP = 0.011  # StopTime "10"


class Write(NamedTuple):
    """One control-OUT transfer."""

    value: int
    index: int
    data: bytes


class Bulk(NamedTuple):
    """One bulk OUT payload."""

    data: bytes


def differences(regs, got, want, also=None) -> str:
    """"0x031 = ff (want f7), ..." for the registers whose value is not the wanted one. `also`: register -> other
    values that are let through."""
    also = also or {}
    return ", ".join(
        f"{reg:#05x} = {g:02x} (want {w:02x})"
        for reg, g, w in zip(regs, got, want)
        if g != w and g not in also.get(reg, ())
    )


class Aborted(Exception):
    pass


class UsbFailed(usb.core.USBError):
    """A USB transfer failed in the middle of a sequence. Still a USBError, so what catches those goes on working;
    the message says where the sequence was."""


START = Write(0x83, 0, bytes([0x0F, 0x01]))
BEFORE_ANY_WRITE = "before any write"


MTRPWR = 0x10  # reg 0x02: motor power


def emergency_stop(reg02: int) -> list[Write]:
    """The vendor driver's way to end a move early (CAsic::MoveWithDetectSensor,
    disassembled): motor power bit of reg 0x02 off, the other bits as they are,
    then feed length 1 so that the step counter finishes. No write to reg 0x0F.
    Run on the scanner 2026-12-07: status shows the move ended within 0.15 s.

    The stop used before, `0f = 00` then `02 = 48`, was tested on 2026-12-07:
    the motor stopped at once (power off), but reg 0x101 went on showing the
    move and then a second one (docs/protocol.md, "Motor stop")."""
    return [
        Write(*t)
        for pairs in ([(0x02, reg02 & ~MTRPWR)], [(0x3D, 0x00), (0x3E, 0x00), (0x3F, 0x01)])
        for t in write_regs(pairs)
    ]


class Cancelled(Aborted):
    """Raised from the sink of a pass to end it early at the person's wish.
    A pass with the chip's own return (reg 0x02 = 30) then ends as the vendor
    driver's StopScanThread ends one: the scan bit is cleared, the motor is left
    alone and the chip brings the holder home. Any other pass gets the motor
    stop."""


class Sequence:
    """One run of a sequence. Every reply is compared with what the scanner
    answered in the recordings; on the first different one the run stops and
    writes nothing more, except a motor stop if the motor bit is set."""

    def __init__(self, io, sleep=time.sleep, clock=time.monotonic):
        self.io, self.sleep, self.clock = io, sleep, clock
        self.model = getattr(io, "model", models.OF135)
        self.profile = self.model.profile
        self.status: list[tuple[str, int]] = []  # (where, reg 0x101) on every change
        self.where = BEFORE_ANY_WRITE
        self.stop_sent = False

    def steps(self) -> dict:
        raise NotImplementedError

    def run(self) -> dict:
        try:
            return self.steps()
        except usb.core.USBError as e:
            # Nothing is sent from here: the transfer failed, and another would most likely fail too (or the scanner
            # was switched off); the caller sees where the sequence was.
            raise UsbFailed(f"USB error at '{self.where}': {e}") from e
        except Aborted:
            if self.where != BEFORE_ANY_WRITE and not self.stop_sent:
                if self.read(REG_STATUS) & MOTORENB:
                    self.stop()
            raise

    # transfers

    def write(self, *pairs: tuple[int, int]) -> None:
        for t in write_regs(pairs):
            self.io.control_out(t.value, t.index, t.data)

    def read(self, reg: int) -> int:
        reply = self.io.control_in(
            (reg & 0x100) | 0x8E, ((reg & 0xFF) << 8) | 0x22, 2, BREQUEST
        )
        if len(reply) != 2 or reply[1] != 0x55:
            raise Aborted(f"reg {reg:#05x}: reply {reply.hex()}")
        if reg == REG_STATUS and (not self.status or self.status[-1][1] != reply[0]):
            self.status.append((self.where, reply[0]))
        return reply[0]

    def expect(self, reg: int, *known: int) -> int:
        got = self.read(reg)
        if got not in known:
            raise Aborted(
                "%s: reg %#05x reads %02x, the vendor traces have %s"
                % (self.where, reg, got, " or ".join(f"{v:02x}" for v in known))
            )
        return got

    def stop(self) -> None:
        self.stop_sent = True
        for t in emergency_stop(self.read(0x02)):
            self.io.control_out(*t)

    def end_access(self) -> None:
        self.io.control_out(0x8C, 0x10, b"\x0d")
        self.io.control_out(0x8C, 0x13, b"\x0d")
        for pair in ((0x0B, 0x64), (0x13, self.profile.reg13), (0x0B, 0x6C)):
            self.write(pair)

    def front_end(self) -> None:
        for addr, value in self.profile.afe_regs:
            t = write_afe(addr, value)
            self.io.control_out(t.value, t.index, t.data)

    def buffer_state(self) -> None:
        reply = self.io.control_in(0x8E, 0x0000, 1, BREQUEST)
        if reply != b"\x00":
            raise Aborted(f"{self.where}: read 0x8e/0x0000 gave {reply.hex()}")

    def set_bit(self, reg_mask: tuple[int, int], on: bool, known: int | tuple) -> None:
        """Reads the register, refuses a value not `known` (one value or several), writes it back with the bit."""
        reg, mask = reg_mask
        value = self.expect(reg, *(known if isinstance(known, tuple) else (known,)))
        self.write((reg, value | mask if on else value & ~mask))

    def upload(self, address: int, data: bytes) -> None:
        setup = address.to_bytes(4, "little") + len(data).to_bytes(4, "little")
        self.io.control_out(0x82, 0x0001, setup)
        self.io.bulk_out(data)
        # The vendor's CIOUSB::EndWriteTransaction reads this byte again while bit 2 or 3 is set (the chip still busy
        # with the write), up to 256 times; 02 is the chip ready. The recordings have 02 at the first read every
        # time; the scanner answered 0a at the first upload of a second trial in a row (2026-12-10, movetest).
        for _ in range(256):
            reply = self.io.control_in(0x8E, 0x0018, 1, BREQUEST)
            if not reply:
                raise Aborted(f"{self.where}: table upload: the chip's reply was empty")
            if not reply[0] & 0x0C:
                break
        if reply != b"\x02":
            raise Aborted(f"{self.where}: table upload answered {reply.hex()}")

    def run_motor(self, time_limit: float, watch=None) -> tuple[int, float]:
        """Start the motor and read reg 0x101 until the motor bit clears. Returns
        the last status and the seconds it took. If the motor bit does not come
        up, the time limit passes or `watch(status, seconds)` names a problem,
        the motor stop is sent and the run aborts."""
        t0 = self.clock()
        problem = None
        try:
            self.io.control_out(START.value, START.index, START.data, allow_motor_start=True)
            started = False
            while True:
                status = self.read(REG_STATUS)
                elapsed = self.clock() - t0
                started = started or bool(status & MOTORENB)
                if started and not status & MOTORENB:
                    break
                if not started and elapsed > NO_START_SECONDS:
                    problem = "the motor bit never came up"
                elif elapsed > time_limit:
                    problem = "the move did not finish in %.1f s" % time_limit
                elif watch:
                    problem = watch(status, elapsed)
                if problem:
                    break
        except BaseException:
            self.stop()
            raise
        if problem:
            self.stop()
            raise Aborted(f"{self.where}: {problem}")
        return status, self.clock() - t0
