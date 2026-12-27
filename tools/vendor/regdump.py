"""Compare register dumps written by the vendor driver.

With `Debug` >= 1 in the vendor config, ScanApi writes the whole ASIC register
file to ~/Documents/RegInfo_MASTER_<stage>.txt at four points: SetScanParam,
Zerooffset, MaximizeGain and StartScan2_Page<n>. Lines look like
"0x001 - 0x23".

    python tools/vendor/regdump.py A.txt B.txt [C.txt ...]   # registers that differ
    python tools/vendor/regdump.py --base A.txt              # A against the vendor base table
"""

from __future__ import annotations

import argparse
import plistlib
import re
import sys
from pathlib import Path

_LINE = re.compile(r"0x([0-9a-fA-F]{3})\s*-\s*0x([0-9a-fA-F]{2})")
VENDOR_PLIST = Path(
    "/Applications/Plustek/OpticFilm135/ScanApi.framework/Versions/A/Resources/"
    "ScanInfoVID_07B3_PID_1422.plist"
)


def load(path: Path) -> dict[int, int]:
    regs = {}
    for m in _LINE.finditer(path.read_text(errors="replace")):
        regs[int(m.group(1), 16)] = int(m.group(2), 16)
    return regs


def vendor_base() -> dict[int, int]:
    if not VENDOR_PLIST.exists():
        sys.exit(f"Plustek's driver config not found: {VENDOR_PLIST} (install the vendor application)")
    with VENDOR_PLIST.open("rb") as f:
        node = next(iter(plistlib.load(f).values()))
    blob = node["0"]
    return {blob[i]: blob[i + 1] for i in range(0, len(blob) - 1, 2)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dumps", nargs="+", type=Path)
    ap.add_argument("--base", action="store_true", help="compare with the vendor base table")
    args = ap.parse_args()

    columns = [(p.stem.replace("RegInfo_MASTER_", ""), load(p)) for p in args.dumps]
    if args.base:
        columns.insert(0, ("vendor-base", vendor_base()))
    regs = sorted(set().union(*(c[1] for c in columns)))
    print("reg    " + "  ".join(f"{name[:14]:>14}" for name, _ in columns))
    shown = 0
    for r in regs:
        values = [c[1].get(r) for c in columns]
        present = {v for v in values if v is not None}
        if len(present) < 2:
            continue
        cells = "  ".join(f"{'--' if v is None else f'0x{v:02x}':>14}" for v in values)
        print(f"0x{r:03x}  {cells}")
        shown += 1
    print(f"{shown} of {len(regs)} registers differ", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
