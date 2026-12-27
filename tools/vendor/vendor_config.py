"""Decode the vendor's per-model config into readable tables.

Reads (never writes) the plist that ships inside Plustek's ScanApi.framework:

    python tools/vendor/vendor_config.py            # summary
    python tools/vendor/vendor_config.py --json     # everything, machine readable

Key syntax in that file, as far as it is understood:

    "0"       base ASIC register table, (register, value) byte pairs
    "@"       analog front end table, (register, value) byte pairs
    "7e"      register 0x7e; a multi-byte value fills 0x7e, 0x7f, ...
    "3c.c0"   register 0x3c, only the bits in mask 0xc0
    "114"     register 0x114 (extended range)
    other     named settings as strings (sensor bits, motor curve, gains)
"""

from __future__ import annotations

import argparse
import json
import plistlib
import re
import sys
from pathlib import Path

DEFAULT = Path(
    "/Applications/Plustek/OpticFilm135/ScanApi.framework/Versions/A/Resources/"
    "ScanInfoVID_07B3_PID_1422.plist"
)
_REG_KEY = re.compile(r"^([0-9a-fA-F]{1,3})(?:\.([0-9a-fA-F]{2}))?$")


def _pairs(blob: bytes) -> list[list[str]]:
    return [[f"0x{blob[i]:02x}", f"0x{blob[i + 1]:02x}"] for i in range(0, len(blob) - 1, 2)]


def decode(node: dict) -> dict:
    out: dict = {"base_regs": [], "afe": [], "reg_overrides": [], "settings": {}, "sections": {}}
    for key, value in node.items():
        if isinstance(value, dict):
            out["sections"][key] = decode(value)
        elif isinstance(value, bytes):
            m = _REG_KEY.match(key)
            if key == "0":
                out["base_regs"] = _pairs(value)
            elif key == "@":
                out["afe"] = _pairs(value)
            elif m:
                out["reg_overrides"].append(
                    {
                        "reg": f"0x{int(m.group(1), 16):03x}",
                        "mask": f"0x{m.group(2)}" if m.group(2) else None,
                        "bytes": value.hex(),
                    }
                )
            else:
                out["settings"][key] = value.hex()
        else:
            out["settings"][key] = value
    return {k: v for k, v in out.items() if v}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("plist", nargs="?", type=Path, default=DEFAULT)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if not args.plist.exists():
        sys.exit(f"config file not found: {args.plist} (pass a path, or install the vendor application)")
    with args.plist.open("rb") as f:
        raw = plistlib.load(f)
    model, node = next(iter(raw.items()))
    cfg = decode(node)
    if args.json:
        json.dump({"model": model, **cfg}, sys.stdout, indent=1)
        print()
        return 0
    print(model)
    print(f"base registers: {len(cfg.get('base_regs', []))} pairs")
    print(f"AFE registers:  {len(cfg.get('afe', []))} pairs")
    print(f"overrides:      {len(cfg.get('reg_overrides', []))}")
    print(f"settings:       {len(cfg.get('settings', {}))}")
    print(f"sections:       {', '.join(cfg.get('sections', {}))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
