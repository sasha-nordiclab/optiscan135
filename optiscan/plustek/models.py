"""The scanners this driver knows, and their settings as the vendor's driver
resolves them from its per-model file.

Two models share the vendor's driver, the chip and the sensor (a line of 5184 pixels at the
vendor's sensor speed 2, 10368 at speed 1):

    OpticFilm 135    07b3:1422   the model this package was written for and
                                 is run on
    OpticFilm 135i   07b3:1436   infrared lamp, 7200 per inch across; its
                                 steps ran on an owner's (2026-12-19 to 22)

Two more have the same kind of chip in another machine, whose holder is pushed by hand; their
sequences are their own (optiscan/plustek/model8200i/):

    OpticFilm 8200i  07b3:1825   ran on two owners' (2026-12-20 to 22)
    OpticFilm 8300i  07b3:181f   ran on one owner's (2026-12-26)

Only the 135 is written to as a whole. To the others a step is sent when it is in `PROVEN` or a
trial build names it (`step_allowed`, asked by optiscan/plustek/chip/usbio.py before every write).
What is written for the 135i, from its owners' recordings of the vendor's program and of VueScan
(docs/protocol.md, "The first recordings of a 135i" and after, "The 135i's own sequences"):

- `Profile`: what the sequence modules take per model (start-up registers,
  the fast table of the start-up clock, what the sensors read). The 135's
  profile is what those modules always sent.
- the sequences themselves, next to the 135's: `start.ColdStart135i`,
  `load.Load135i`, `quit.Quit135i`. They are replayed against the owners'
  recordings (tests/models/test_135i.py): the logs are in recordings/, the
  image data is not in the repository.

`resolve` gives the registers and named settings of a mode from the vendor's
file, the way that reproduces the tables recorded from the 135
(tests/driver/test_models.py), and the `OF135I_` tables hold what comes out
different for the 135i. The vendor's files are not part of this repository;
the tests that read them are skipped where they are absent.
"""

from __future__ import annotations

import plistlib
import re
from pathlib import Path
from typing import NamedTuple

from optiscan.plustek.chip.tables import AFE_REGS, BASE_REGS, EXT_REGS

from .chip import motor_tables, shading

VENDOR_ID = 0x07B3


class Profile(NamedTuple):
    """What is different for each model in the sequences: the values it is sent and the steps the vendor's program
    makes with it. The modules ask the profile and not which model it is; what a scan is sent besides (line, tables,
    clock) is session.Shape. The defaults are the 135's."""
    base_regs: tuple    # the start-up table, in the order it is written
    ext_regs: tuple     # registers above 0xff, written after it
    afe_regs: tuple     # the front end at start-up
    reg13: int          # written to reg 0x13 when a buffer access ends (the config's SDRAMRefreshTime)
    start_table: tuple  # step periods of a fast move with the start-up clock
    # the levels of the vendor's file, of full scale 0x10000, per channel
    line_gain: tuple = (0x14000, 0x14000, 0x14000)  # LINEGAIN: what the gain codes bring the white line to
    pixel_gain: tuple = shading.PIXELGAIN           # PIXELGAIN: what the shading table brings it to
    # what this package does with the model
    vendor_only: bool = False         # its calibration is the vendor's only: nothing else is in an owner's recordings
    pass_dpis: tuple = (300, 3600, 7200)  # of the passes of a scan frame by frame (7200: both rows of the sensor, widescan.py)
    preview_exposure: float = 1       # the shortest of a preview pass (framescan.py, PREVIEW_LATE and after)
    # steps of the vendor's program
    setup_reads: tuple = (1, 0.022, 2)  # before a scan is set up: reads of the status, the pause, reads after it
    stopped_at_once: bool = False     # a block of lines may be over at the first look, and then has no pause after it
    period_read_back: bool = False    # the line period is read back before the pass starts
    pins_vary: bool = False           # reg 0x31 may read with the bits that differ from unit to unit
    waits_for_holder: bool = True     # the end of a pass is sent when the holder is back; False: while it is on its way
    # what its pictures are reckoned with
    seconds_per_line: float = 0.0056  # of a pass at 3600 dpi and exposure 1
    well: int = 50000                 # counts at unit gain at which a pixel runs full; measured on the 135 only
    across: tuple = (942, 4432)       # the pixels of a line between which the film lies in the strip holder (frames.ACROSS)


class Model(NamedTuple):
    name: str
    product_id: int
    writable: bool   # sequences of this package were run on it
    config: str      # the vendor's settings file for it
    infrared: bool = False  # has the infrared light (dust from an infrared pass)

    @property
    def profile(self) -> Profile:
        return PROFILES[self.product_id]

    @property
    def key(self) -> str:
        """The model in the files of a scan (scan.json "model") and on the command line."""
        return KEYS[self.product_id]


KEYS = {0x1422: "135", 0x1436: "135i", 0x1825: "8200i", 0x181F: "8300i"}
BY_HAND = ("8200i", "8300i")  # the holder is pushed by hand and scanned a frame at a time; their scans are kept so

OF135 = Model("OpticFilm 135", 0x1422, True, "ScanInfoVID_07B3_PID_1422.plist")
OF135I = Model("OpticFilm 135i", 0x1436, False, "ScanInfoVID_07B3_PID_1436.plist", infrared=True)
MODELS = {m.product_id: m for m in (OF135, OF135I)}
# Another machine with the same kind of chip (optiscan/plustek/model8200i/of8200i.py): the sequences of the models above must never be sent to
# it. usbio.UsbIo opens it only when asked for TRIAL_MODELS too, as the command line and the editor do; its own driver
# (optiscan/plustek/model8200i/driver8200i.py) sends to it, a step at a time (`step_allowed`).
OF8200I = Model("OpticFilm 8200i Ai", 0x1825, False, "", infrared=True)
# The 8200i's sister: the same chip, the same order of a scan, a sensor timing, a clock and motor curves of its own
# (optiscan/plustek/model8200i/of8200i.py, `PROFILES`; read from one owner's logs, docs/protocol.md, "The OpticFilm 8300i").
OF8300I = Model("OpticFilm 8300i", 0x181F, False, "", infrared=True)
TRIAL_MODELS = {m.product_id: m for m in (OF8200I, OF8300I)}

NOT_WRITABLE = (
    "this is an %s: the 135's own commands are not sent to it, its registers are different. "
    "`status` reads any model; what else runs on this one: docs/driver.md"
)

# A model that is not writable as a whole is written to step by step (docs/plan.md, item 3): a step is one
# sequence of this package, and it enters PROVEN for the model once an owner's archive shows it ran on a scanner
# of that model. Until then a step is sent only by a build made for that trial, which names it in the
# environment (OPTISCAN_TRIAL=start,load): one new kind of risk a build.
# "preview" and "frames" are not the vendor's: the 135's passes of a strip (optiscan/plustek/sequences/framescan.py) on that model
# "out": a holder left inside, an inch out (start.BringOut135i); "infrared": the vendor's scan with infrared lines in turn (optiscan/plustek/model135i/toggle.py)
# "again": passes from the state a pass leaves, without a new load; "reload": the load after an eject, without the
# scanner switched off; "ultra": 7200 dpi, both rows of the sensor, the vendor's whole scan; "ultra-frames": frames at
# 7200 by passes of our own on that line (optiscan/plustek/model135i/driver135i.py; written 2026-12-28, run on no scanner).
# The 8200i's and the 8300i's have names of their own, so that a trial of one model opens nothing on another.
# "restart": the start sent to a scanner that was started before; "home": the carriage brought home by the start-up block;
# "fine": a pass in eighth steps of the motor, where the vendor's makes quarter ones (of8200i.image_pass)
STEPS = ("start", "load", "calibrate", "scan", "infrared", "eject", "quit", "out", "preview", "frames", "again", "reload", "ultra",
         "ultra-frames",
         "8200i-start", "8200i-scan", "8200i-infrared", "8200i-restart", "8200i-home", "8200i-fine",
         "8300i-start", "8300i-scan", "8300i-infrared")
# What each of these ran on: docs/plan.md, item 3 and 5.3. Released as experimental at the author's word (2026-12-22), from
# one owner's 135i and two 8200i's (an Ai and an SE); the 8300i's (2026-12-26) from one owner's SE. Not among them, and still
# for a trial build only: "calibrate" and "ultra-frames" of the 135i and "8200i-fine".
PROVEN: dict = {
    0x1436: frozenset({"start", "load", "scan", "infrared", "eject", "quit", "out", "preview", "frames", "again", "reload", "ultra"}),
    0x1825: frozenset({"8200i-start", "8200i-scan", "8200i-infrared", "8200i-restart", "8200i-home"}),
    0x181F: frozenset({"8300i-start", "8300i-scan", "8300i-infrared"}),
}
TRIAL_VARIABLE = "OPTISCAN_TRIAL"
STEP_REFUSED = (
    "this is an %s: `%s` has not run on one yet (docs/plan.md, item 3). It is sent only by a build made for "
    "that trial (" + TRIAL_VARIABLE + ")"
)


def trial_steps(environ=None) -> frozenset:
    """The steps this run may try on a model they are not proven on."""
    import os

    named = (os.environ if environ is None else environ).get(TRIAL_VARIABLE, "")
    return frozenset(name.strip() for name in named.split(",") if name.strip()) & frozenset(STEPS)


def step_model(step: str) -> str:
    """The key of the model `step` is a sequence of: the one its name begins with, else the 135i."""
    return next((key for key in BY_HAND if step.startswith(key + "-")), KEYS[OF135I.product_id])


def step_allowed(model: "Model", step: str | None, environ=None) -> bool:
    """Whether the sequence `step` may write to a scanner of `model`: one of its own, whatever a trial build names."""
    if model.writable:
        return True
    if step is None or step_model(step) != KEYS.get(model.product_id):
        return False
    return step in PROVEN.get(model.product_id, ()) or step in trial_steps(environ)


def by_product(product_id: int) -> Model:
    return MODELS[product_id]


def has_infrared(name: str | None) -> bool:
    """Whether the model of this name (as `status` gives it) has the infrared light."""
    name = (name or "").removesuffix(" (simulated)")  # app/scanning/simulated.py: the scanner played by files says so in its name
    return any(m.infrared for m in {**MODELS, **TRIAL_MODELS}.values() if m.name == name)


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
# Reg 0x37 is not from the file: the driver reads it first and writes 15 with bit 7 as it read it (15 after
# power-on in two recordings, 95 from a scanner left by an infrared scan; the 135 is sent 21).
OF135I_REG37 = 0x15
# The motor curve of the 135i (30, 2500, 180), and its fast tables: half the top rate (the file's
# MotorBackRatio 50) at twice the tick, which is the table of every fast move in the recordings.
OF135I_CURVE = (30, 2500, 180)
OF135I_BACK_RATIO = 50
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


PROFILES = {
    OF135.product_id: Profile(BASE_REGS, EXT_REGS, AFE_REGS, 0x0F, motor_tables.STARTUP_MOVE),
    OF135I.product_id: Profile(
        tuple((reg, {**OF135I_START, 0x37: OF135I_REG37}.get(reg, value)) for reg, value in BASE_REGS),
        EXT_REGS, AFE_REGS, 0x0D,
        motor_tables.curve_table(500, fast=True, curve=OF135I_CURVE, back_ratio=OF135I_BACK_RATIO),
        line_gain=(0xD600, 0xD600, 0xD600),  # below full scale
        pixel_gain=shading.PIXELGAIN_135I,
        vendor_only=True,
        pass_dpis=(300, 3600),  # one row of the sensor only
        # Its line period is 3.72 ms where the 135's is 5.6: at exposure 1 a preview of 300 dpi would want the holder
        # faster than its curve goes, and 1.5 makes every step period what the 135's is at exposure 1.
        preview_exposure=1.5,
        setup_reads=(2, 0.009, 3),  # both recordings of a scan
        stopped_at_once=True,
        period_read_back=True,
        pins_vary=True,
        waits_for_holder=False,
        seconds_per_line=0.003735,  # 5364 lines at exposure 2 in 40.07 s, 5388 at 1 in 20.13 s (an owner's, 2026-12-21)
        across=(978, 4420),         # two units: 976 to 984 and 4401 to 4440; a third 870 to 4297 (frames.film_place)
    ),
}
