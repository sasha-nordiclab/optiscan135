"""The scanners this driver knows, and their settings as the vendor's driver
resolves them from its per-model file.

Two models share the vendor's driver, the chip and the sensor (a line of 5184 pixels at the
vendor's sensor speed 2, 10368 at speed 1):

    OpticFilm 135    07b3:1422   everything in this package was written from
                                 recordings of this model and run on it
    OpticFilm 135i   07b3:1436   infrared lamp, 7200 per inch across; nothing
                                 here was ever sent to one

For the 135i the package only reads (`status`). Every sequence here replays
what the vendor's driver sent to a 135; the 135i differs in registers that
are not understood (docs/protocol.md, "The 135i in the vendor driver of
2025") and in its motor curve, and there is no recording of one. So writes
to a 135i are refused (optiscan/usbio.py), with no switch to lift that: a switch
would send the 135's tables.

What is here for the 135i is the groundwork: `resolve` gives the registers
and named settings of a mode from the vendor's file, the way that reproduces
the tables recorded from the 135 (tests/test_models.py), and `OF135I` holds
what comes out different for the 135i. The vendor's files are not part of
this repository; the tests that read them are skipped where they are absent.
"""

from __future__ import annotations

import plistlib
import re
from pathlib import Path
from typing import NamedTuple

VENDOR_ID = 0x07B3


class Model(NamedTuple):
    name: str
    product_id: int
    writable: bool   # sequences of this package were run on it
    config: str      # the vendor's settings file for it


OF135 = Model("OpticFilm 135", 0x1422, True, "ScanInfoVID_07B3_PID_1422.plist")
OF135I = Model("OpticFilm 135i", 0x1436, False, "ScanInfoVID_07B3_PID_1436.plist")
MODELS = {m.product_id: m for m in (OF135, OF135I)}

# Scanners known by their USB id that this package's driver never opens: another driver scans them, and the
# application hands their frames to the editor (optiscan/of8300i.py). The 8300i is another machine (a holder pushed by
# hand, a carriage inside), so not even the read-only `status` of the 135 is sent to it.
OF8300I = Model("OpticFilm 8300i", 0x181F, False, "")
ELSEWHERE = {OF8300I.product_id: (OF8300I, "pyopticfilm: Scan frame in the application, or `optiscan 8300i scan`")}

# Scanners only named when they are on USB, so that the message says what is plugged in: nothing is sent to them and
# nothing here scans them. The ids are the ones pyopticfilm's README lists.
NAMED = {
    0x0C3B: "OpticFilm 7600i", 0x130C: "OpticFilm 8100", 0x130D: "OpticFilm 8200i",
    0x1824: "OpticFilm 8100 (V2)", 0x1825: "OpticFilm 8200i SE",
}

NOT_WRITABLE = (
    "this is an %s: only `status` works with it. Nothing in this driver was ever "
    "sent to one, and its registers differ from the 135's (docs/protocol.md)"
)


def by_product(product_id: int) -> Model:
    return MODELS[product_id]


class Settings(NamedTuple):
    regs: dict    # register -> value
    afe: dict     # front-end register -> value
    named: dict   # the other keys, names in upper case


_REG_KEY = re.compile(r"^([0-9a-fA-F]{1,3})(?:\.([0-9a-fA-F]{2}))?$")


def load(path: Path) -> dict:
    """The one section of a vendor settings file."""
    with Path(path).open("rb") as f:
        return next(iter(plistlib.load(f).values()))


def _apply(out: Settings, node: dict) -> None:
    for key, value in node.items():
        if isinstance(value, dict) or key == "#INCLUDE":
            continue
        if not isinstance(value, bytes):
            out.named[key.upper()] = value
            continue
        m = _REG_KEY.match(key)
        if key in ("0", "@"):                 # tables of (register, value) pairs
            (out.regs if key == "0" else out.afe).update(zip(value[0::2], value[1::2]))
        elif m and m.group(2):                # "35.80": the bits of the mask only
            reg, mask = int(m.group(1), 16), int(m.group(2), 16)
            out.regs[reg] = (out.regs.get(reg, 0) & ~mask) | (value[0] & mask)
        elif m:                               # "7d": this register and the ones after it
            for i, byte in enumerate(value):
                out.regs[int(m.group(1), 16) + i] = byte


def resolve(config: dict, *path: str) -> Settings:
    """Settings of the mode at `path` (say "Negative", "Color", "3600"; no
    path: the start-up tables). The base table first, then the keys of the top
    level, then each section on the way down; a section that includes another
    (`#INCLUDE`, the `Speed` tables) takes that one before its own keys."""
    out = Settings({}, {}, {})
    _apply(out, {"0": config["0"]})
    _apply(out, {k: v for k, v in config.items() if k != "0"})
    node = config
    for name in path:
        node = next(v for k, v in node.items() if k.lower() == name.lower() and isinstance(v, dict))
        if "#INCLUDE" in node:
            _apply(out, config[node["#INCLUDE"].split("\\")[-1]])
        _apply(out, node)
    return out


# The 135i against the 135, from the vendor's files of driver 2.8.8.2
# (2025-11-18). Start-up tables: registers that differ.
OF135I_START = {0x35: 0xFB, 0x3B: 0x00, 0x3C: 0x00}
# Negative, colour, 3600: registers that differ from the table the 135 is
# sent (session.SCAN_MODE_TABLE). 0x90-0x92 is EXPB = 11000.
OF135I_SCAN_MODE = {0x15: 0x90, 0x3B: 0x00, 0x3C: 0x01, 0x90: 0x00, 0x91: 0x2A, 0x92: 0xF8}
# Front end at the start of a scan: gain codes 1c and offsets 80 (the 135: 0).
OF135I_AFE = {2: 0x1C, 3: 0x1C, 4: 0x1C, 5: 0x80, 6: 0x80, 7: 0x80}
# Named settings of that mode that differ (the 135's value, the 135i's).
OF135I_NAMED = {
    "LINEGAIN": ("0x14000,0x14000,0x14000", "0xd600,0xd600,0xd600"),
    "PIXELGAIN": ("0x14000,0x14000,0x15000", "0x14000,0x14800,0x15600"),
    "AREASHADING": ("0,0,10400,384,1", "0,0,10400,384,0"),
    "STAGGEREDLINE": ("-4", "4"),
    "SYSTEMCLOCK": ("40", "60"),
    "SHUTTERREG": (None, "0x15,0x10"),
    "IRMASK": (None, "0x32,0x20,0x20"),
    "ENABLELIGHTIRTOGGLESCAN": (None, "1"),
    "SDRAMREFRESHTIME": (None, "0x0d"),
    "POLLINGBUTTONEVENT": (None, "0"),
    "WIASUPPORTINT": (None, "1"),
}
OF135I_MOTOR_CURVE = ("30,3000,180", "30,2500,180")
