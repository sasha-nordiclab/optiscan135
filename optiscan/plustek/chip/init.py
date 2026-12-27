"""Scanner initialisation without motion.

`init_transfers()` reproduces the first block the vendor driver sends after it
opens the scanner (USB trace 2026-12-06, t = 0.727-0.847 s): soft reset, base
register table, extended registers, bulk FIFO reset, AFE registers. The vendor's
SPI flash accesses in that block are left out.

`idle_transfers()` then puts reg 0x02 and 0x03 into the values the vendor driver
keeps while idle. Nothing here starts the motor or a scan.
"""

from __future__ import annotations

from typing import Iterator, NamedTuple

from .tables import AFE_REGS, BASE_REGS, EXT_REGS

VALUE_SET_REGISTER = 0x83
VALUE_BUF_ENDACCESS = 0x8C
BATCH_PAIRS = 32  # 64 bytes per control transfer, as the vendor driver sends

REG_AFE_ADDR, REG_AFE_DATA_HI, REG_AFE_DATA_LO = 0x51, 0x5D, 0x5E


class Transfer(NamedTuple):
    """One vendor control-OUT transfer."""

    value: int
    index: int
    data: bytes


def write_regs(pairs) -> Iterator[Transfer]:
    """Register writes as transfers; registers above 0xFF go in their own transfer."""
    pairs = list(pairs)
    for ext in (0, 0x100):
        group = [(r & 0xFF, v) for r, v in pairs if (r & 0x100) == ext]
        for i in range(0, len(group), BATCH_PAIRS):
            data = bytes(b for pair in group[i : i + BATCH_PAIRS] for b in pair)
            yield Transfer(VALUE_SET_REGISTER | ext, 0, data)


def write_afe(addr: int, value: int) -> Transfer:
    (t,) = write_regs(
        [(REG_AFE_ADDR, addr), (REG_AFE_DATA_HI, value >> 8), (REG_AFE_DATA_LO, value & 0xFF)]
    )
    return t


def init_transfers() -> list[Transfer]:
    out: list[Transfer] = []
    out += write_regs([(0x0E, 0x00)])  # soft reset
    out += write_regs(BASE_REGS)
    out += write_regs(EXT_REGS)
    out.append(Transfer(VALUE_BUF_ENDACCESS, 0x10, b"\x0d"))
    out.append(Transfer(VALUE_BUF_ENDACCESS, 0x13, b"\x0d"))
    for pair in ((0x0B, 0x64), (0x13, 0x0F), (0x0B, 0x6C)):
        out += write_regs([pair])
    out += write_regs([(0x0A, 0x48)])
    out += [write_afe(addr, value) for addr, value in AFE_REGS]
    return out


def idle_transfers() -> list[Transfer]:
    out: list[Transfer] = []
    out += write_regs([(0x03, 0x00)])
    out += write_regs([(0x02, 0x58)])
    return out
