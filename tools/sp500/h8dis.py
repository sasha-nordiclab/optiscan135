"""A small disassembler of the H8S program of the Frontier SP-500's lights and mechanics board, which Ghidra has no module for.

Enough to follow a routine: lengths, calls, branches, moves and compares; what it does not know it prints as bytes. Written
2026-12-28 to read how the board takes LED currents (docs/sp500.md, "Currents for a session"). The program is Fujifilm's and is
not in the repository: the two pieces of it lie in `local/sp500-firmware/`, or in the folder named with --firmware.

    python3 tools/sp500/h8dis.py d77c d82a          the instructions from one address to another
    python3 tools/sp500/h8dis.py --text 1f0a2       the text that begins at an address
    python3 tools/sp500/h8dis.py --find a027        where these bytes are
"""

import argparse
import re
from pathlib import Path

PIECES = (
    (0x8100, "H8S25_00008100.bin"),
    (0x1EA96, "H8S25_0001ea96.bin"),
)  # where each piece is loaded
SEG = []


def load(folder: Path) -> None:
    SEG[:] = [(base, (folder / name).read_bytes()) for base, name in PIECES]


def rd(a, n):
    for b, blob in SEG:
        if b <= a < b + len(blob):
            return blob[a - b : a - b + n]
    return b""


CC = [
    "bra",
    "brn",
    "bhi",
    "bls",
    "bcc",
    "bcs",
    "bne",
    "beq",
    "bvc",
    "bvs",
    "bpl",
    "bmi",
    "bge",
    "blt",
    "bgt",
    "ble",
]
R8 = [
    "r0h",
    "r1h",
    "r2h",
    "r3h",
    "r4h",
    "r5h",
    "r6h",
    "r7h",
    "r0l",
    "r1l",
    "r2l",
    "r3l",
    "r4l",
    "r5l",
    "r6l",
    "r7l",
]
R16 = [
    "r0",
    "r1",
    "r2",
    "r3",
    "r4",
    "r5",
    "r6",
    "r7",
    "e0",
    "e1",
    "e2",
    "e3",
    "e4",
    "e5",
    "e6",
    "e7",
]


def er(n):
    return "er%d" % (n & 7)


def s8(x):
    return x - 256 if x > 127 else x


def s16(x):
    return x - 65536 if x > 32767 else x


def movtail(a, sz):
    """decode a mov-like op at a for size b/w/l (used after prefixes). returns (len,text,None)"""
    b = rd(a, 10)
    op = b[0]
    reg = {"b": R8, "w": R16, "l": [er(i) for i in range(16)]}[sz]
    n = "mov." + sz
    if op in (0x68, 0x69):
        r = reg[b[1] & 15]
        m = "@" + er(b[1] >> 4)
        return 2, (n + " %s,%s" % (r, m) if b[1] & 0x80 else n + " %s,%s" % (m, r))
    if op in (0x6A, 0x6B):
        h = b[1] >> 4
        r = reg[b[1] & 15]
        if h in (0, 8):
            m = "@0x%04x:16" % (b[2] << 8 | b[3])
            L = 4
        elif h in (2, 0xA):
            m = "@0x%08x:32" % int.from_bytes(b[2:6], "big")
            L = 6
        else:
            return (6 if h in (1, 3) and (b[1] & 15) == 0 else 4), "?6a %s" % b[
                :8
            ].hex() if True else ""
        return L, (n + " %s,%s" % (r, m) if h & 8 else n + " %s,%s" % (m, r))
    if op in (0x6C, 0x6D):
        r = reg[b[1] & 15]
        e = er(b[1] >> 4)
        return 2, (n + " %s,@-%s" % (r, e) if b[1] & 0x80 else n + " @%s+,%s" % (e, r))
    if op in (0x6E, 0x6F):
        r = reg[b[1] & 15]
        m = "@(%d,%s)" % (s16(b[2] << 8 | b[3]), er(b[1] >> 4))
        return 4, (n + " %s,%s" % (r, m) if b[1] & 0x80 else n + " %s,%s" % (m, r))
    if op == 0x78:
        r = reg[b[3] & 15]
        m = "@(0x%x:32,%s)" % (int.from_bytes(b[4:8], "big"), er(b[1] >> 4))
        return 8, (n + " %s,%s" % (r, m) if b[3] & 0x80 else n + " %s,%s" % (m, r))
    return 2, "?tail %s" % b[:4].hex()


def dis(a):
    """returns (length, text, kind, target) kind in None,'call','jmp','br','ret'"""
    b = rd(a, 12)
    if len(b) < 2:
        return 2, "??", None, None
    op = b[0]
    x = b[1]
    hi = x >> 4
    lo = x & 15
    if op == 0x00:
        return 2, "nop", None, None
    if op == 0x01:
        if x == 0x00:
            L, t = movtail(a + 2, "l")
            return 2 + L, t, None, None
        if x in (0x40, 0x41):
            L, t = movtail(a + 2, "w")
            return 2 + L, "ldc/stc " + t, None, None
        if x == 0x80:
            return 2, "sleep", None, None
        if x in (0x10, 0x20, 0x30):
            return 4, "ldm/stm %s" % b[2:4].hex(), None, None
        return 4, "op01 %s" % b[:4].hex(), None, None
    if op in (0x02, 0x03, 0x04, 0x05, 0x06, 0x07):
        return 2, "ccr-op %02x %02x" % (op, x), None, None
    if op == 0x08:
        return 2, "add.b %s,%s" % (R8[hi], R8[lo]), None, None
    if op == 0x09:
        return 2, "add.w %s,%s" % (R16[hi], R16[lo]), None, None
    if op == 0x0A:
        return (
            2,
            ("inc.b %s" % R8[lo] if hi == 0 else "add.l %s,%s" % (er(hi), er(lo))),
            None,
            None,
        )
    if op == 0x0B:
        return (
            2,
            {
                0: "adds #1,",
                8: "adds #2,",
                9: "adds #4,",
                5: "inc.w #1,",
                7: "inc.l #1,",
                0xD: "inc.w #2,",
                0xF: "inc.l #2,",
            }.get(hi, "?0b ")
            + (R16[lo] if hi in (5, 0xD) else er(lo)),
            None,
            None,
        )
    if op == 0x0C:
        return 2, "mov.b %s,%s" % (R8[hi], R8[lo]), None, None
    if op == 0x0D:
        return 2, "mov.w %s,%s" % (R16[hi], R16[lo]), None, None
    if op == 0x0E:
        return 2, "addx %s,%s" % (R8[hi], R8[lo]), None, None
    if op == 0x0F:
        return 2, ("daa" if hi == 0 else "mov.l %s,%s" % (er(hi), er(lo))), None, None
    if op in (0x10, 0x11, 0x12, 0x13):
        nm = {0x10: "shl", 0x11: "shr", 0x12: "rotxl", 0x13: "rot"}[op]
        return (
            2,
            "%s(%x) %s"
            % (
                nm,
                hi,
                (
                    R8[lo]
                    if hi in (0, 4, 8, 0xC)
                    else R16[lo]
                    if hi in (1, 5, 9, 0xD)
                    else er(lo)
                ),
            ),
            None,
            None,
        )
    if op in (0x14, 0x15, 0x16, 0x18, 0x1C):
        nm = {0x14: "or.b", 0x15: "xor.b", 0x16: "and.b", 0x18: "sub.b", 0x1C: "cmp.b"}[
            op
        ]
        return 2, "%s %s,%s" % (nm, R8[hi], R8[lo]), None, None
    if op == 0x17:
        nm = {
            0: "not.b",
            1: "not.w",
            3: "not.l",
            5: "extu.w",
            7: "extu.l",
            8: "neg.b",
            9: "neg.w",
            0xB: "neg.l",
            0xD: "exts.w",
            0xF: "exts.l",
        }.get(hi, "?17")
        return (
            2,
            "%s %s"
            % (
                nm,
                (
                    R8[lo]
                    if hi in (0, 8)
                    else R16[lo]
                    if hi in (1, 5, 9, 0xD)
                    else er(lo)
                ),
            ),
            None,
            None,
        )
    if op == 0x19:
        return 2, "sub.w %s,%s" % (R16[hi], R16[lo]), None, None
    if op == 0x1A:
        return (
            2,
            ("dec.b %s" % R8[lo] if hi == 0 else "sub.l %s,%s" % (er(hi), er(lo))),
            None,
            None,
        )
    if op == 0x1B:
        return (
            2,
            {
                0: "subs #1,",
                8: "subs #2,",
                9: "subs #4,",
                5: "dec.w #1,",
                7: "dec.l #1,",
                0xD: "dec.w #2,",
                0xF: "dec.l #2,",
            }.get(hi, "?1b ")
            + (R16[lo] if hi in (5, 0xD) else er(lo)),
            None,
            None,
        )
    if op == 0x1D:
        return 2, "cmp.w %s,%s" % (R16[hi], R16[lo]), None, None
    if op == 0x1E:
        return 2, "subx %s,%s" % (R8[hi], R8[lo]), None, None
    if op == 0x1F:
        return 2, ("das" if hi == 0 else "cmp.l %s,%s" % (er(hi), er(lo))), None, None
    if 0x20 <= op <= 0x2F:
        return 2, "mov.b @0xffff%02x:8,%s" % (x, R8[op & 15]), None, None
    if 0x30 <= op <= 0x3F:
        return 2, "mov.b %s,@0xffff%02x:8" % (R8[op & 15], x), None, None
    if 0x40 <= op <= 0x4F:
        t = a + 2 + s8(x)
        return 2, "%s 0x%x" % (CC[op & 15], t), ("jmp" if op == 0x40 else "br"), t
    if op in (0x50, 0x51, 0x52, 0x53):
        return (
            2,
            "%s %s,%s"
            % (
                ["mulxu.b", "divxu.b", "mulxu.w", "divxu.w"][op - 0x50],
                R8[hi] if op < 0x52 else R16[hi],
                R16[lo] if op < 0x52 else er(lo),
            ),
            None,
            None,
        )
    if op == 0x54:
        return 2, "rts", "ret", None
    if op == 0x55:
        t = a + 2 + s8(x)
        return 2, "bsr 0x%x" % t, "call", t
    if op == 0x56:
        return 2, "rte", "ret", None
    if op == 0x57:
        return 2, "trapa #%d" % (hi & 3), None, None
    if op == 0x58:
        t = a + 4 + s16(b[2] << 8 | b[3])
        return 4, "%s 0x%x" % (CC[hi], t), ("jmp" if hi == 0 else "br"), t
    if op == 0x59:
        return 2, "jmp @%s" % er(hi), "ret", None
    if op == 0x5A:
        t = int.from_bytes(b[1:4], "big")
        return 4, "jmp 0x%x" % t, "jmp", t
    if op == 0x5B:
        return 2, "jmp @@%02x" % x, "ret", None
    if op == 0x5C:
        t = a + 4 + s16(b[2] << 8 | b[3])
        return 4, "bsr 0x%x" % t, "call", t
    if op == 0x5D:
        return 2, "jsr @%s" % er(hi), "icall", None
    if op == 0x5E:
        t = int.from_bytes(b[1:4], "big")
        return 4, "jsr 0x%x" % t, "call", t
    if op == 0x5F:
        return 2, "jsr @@%02x" % x, "icall", None
    if 0x60 <= op <= 0x67:
        return (
            2,
            "%s %s,%s"
            % (
                ["bset", "bnot", "bclr", "btst", "or.w", "xor.w", "and.w", "bst/bist"][
                    op - 0x60
                ],
                (R8[hi] if op < 0x64 else R16[hi] if op < 0x67 else "#%d" % (hi & 7)),
                (R8[lo] if op < 0x64 or op == 0x67 else R16[lo]),
            ),
            None,
            None,
        )
    if op in (0x68, 0x6C, 0x6E):
        L, t = movtail(a, "b")
        return L, t, None, None
    if op in (0x69, 0x6D, 0x6F):
        L, t = movtail(a, "w")
        return L, t, None, None
    if op == 0x6A:
        if hi in (0, 2, 8, 0xA):
            L, t = movtail(a, "b")
            return L, t, None, None
        if hi in (1,):
            return (
                6,
                "bitop @0x%04x:16 %s" % (b[2] << 8 | b[3], b[4:6].hex()),
                None,
                None,
            )
        if hi in (3,):
            return (
                8,
                "bitop @0x%08x:32 %s" % (int.from_bytes(b[2:6], "big"), b[6:8].hex()),
                None,
                None,
            )
        return 4, "op6a %s" % b[:4].hex(), None, None
    if op == 0x6B:
        L, t = movtail(a, "w")
        return L, t, None, None
    if 0x70 <= op <= 0x77:
        return (
            2,
            "%s #%d,%s"
            % (
                ["bset", "bnot", "bclr", "btst", "bor", "bxor", "band", "bld"][
                    op - 0x70
                ],
                hi & 7,
                R8[lo],
            ),
            None,
            None,
        )
    if op == 0x78:
        if b[2] == 0x6A:
            L, t = movtail(a, "b")
            return L, t, None, None
        L, t = movtail(a, "w")
        return L, t, None, None
    if op == 0x79:
        nm = (
            ["mov.w", "add.w", "cmp.w", "sub.w", "or.w", "xor.w", "and.w"][hi]
            if hi < 7
            else "?79"
        )
        return 4, "%s #0x%x,%s" % (nm, b[2] << 8 | b[3], R16[lo]), None, None
    if op == 0x7A:
        nm = (
            ["mov.l", "add.l", "cmp.l", "sub.l", "or.l", "xor.l", "and.l"][hi]
            if hi < 7
            else "?7a"
        )
        return (
            6,
            "%s #0x%x,%s" % (nm, int.from_bytes(b[2:6], "big"), er(lo)),
            None,
            None,
        )
    if op == 0x7B:
        return 4, "eepmov", None, None
    if op in (0x7C, 0x7D):
        return 4, "bitop @%s %s" % (er(hi), b[2:4].hex()), None, None
    if op in (0x7E, 0x7F):
        return 4, "bitop @0xffff%02x:8 %s" % (x, b[2:4].hex()), None, None
    nm = ["add.b", "addx", "cmp.b", "subx", "or.b", "xor.b", "and.b", "mov.b"][
        (op >> 4) - 8
    ]
    return 2, "%s #0x%02x,%s" % (nm, x, R8[op & 15]), None, None


def linear(a, end):
    while a < end:
        L, t, k, tg = dis(a)
        print("%06x  %-20s %s" % (a, rd(a, L).hex(), t))
        a += L


def text(a):
    s = b""
    while (c := rd(a, 1)) and c != b"\0" and len(s) < 120:
        s += c
        a += 1
    return s


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--firmware",
        type=Path,
        default=Path("local/sp500-firmware"),
        help="the folder with the board's program",
    )
    parser.add_argument(
        "--text", action="store_true", help="print the text at each address"
    )
    parser.add_argument(
        "--find", action="store_true", help="print where the bytes (hex) are"
    )
    parser.add_argument(
        "where",
        nargs="+",
        help="addresses in hex: START END; or what --text and --find take",
    )
    args = parser.parse_args(argv)
    load(args.firmware)
    if args.text:
        for at in args.where:
            print(at, repr(text(int(at, 16))))
    elif args.find:
        for base, blob in SEG:
            for found in re.finditer(
                re.escape(bytes.fromhex("".join(args.where))), blob
            ):
                print(f"{base + found.start():06x}")
    else:
        linear(int(args.where[0], 16), int(args.where[1], 16))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
