"""Bring the rows of a pass at sensor speed 1 together again.

    python3 tools/passes/wide.py local/scans/<time>

Reads sensor.raw, sensor.json and the still lines of the scan directory and
writes pass.raw and pass.json beside them (optiscan/picture/wide.py), then
`optiscan frames <dir>/pass.raw` or tools/passes/positive.py take it from there. Needs
numpy (it comes with the extra "editor"). Nothing here talks to the scanner.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from optiscan.picture import wide  # noqa: E402


def main(argv) -> int:
    if len(argv) != 1 or not (Path(argv[0]) / "sensor.json").is_file():
        print(__doc__)
        return 1
    wide.develop(Path(argv[0]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
