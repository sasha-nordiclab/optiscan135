"""Masks from the dust marks of a scan (made in the Dust tab of the editor,
see app/scans/dust.py): mask-N.png (0, 128 scratch, 255 dust) for every frame with
marks, in <scan>/OptiScan data/dust-marks/. Nothing here talks to the scanner.

    .venv/bin/python tools/passes/dustmark.py local/scans/<time>
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from app.scans import dust  # noqa: E402
from app.scans import openscan  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("scan", type=Path, help="the folder of a scan (with pass.raw)")
    args = p.parse_args()
    if not (args.scan / "pass.raw").exists():
        raise SystemExit(f"no pass.raw in {args.scan}")
    try:
        mirror = bool(json.loads((args.scan / "scan.json").read_text()).get("mirror"))
    except (OSError, ValueError):
        mirror = False
    scan = openscan.Scan(args.scan.resolve(), mirror)
    scan.load()
    if scan.error:
        raise SystemExit(scan.error)
    marks = dust.Marks(scan)
    for n in range(1, marks.count + 1):
        if marks.entry(n).get("marks"):
            mask = marks.mask(n)
            if mask is None:
                continue
            mask.save(marks.out / f"mask-{n}.png")
            print(f"{marks.out / f'mask-{n}.png'}: {len(marks.entry(n)['marks'])} marks")


if __name__ == "__main__":
    main()
