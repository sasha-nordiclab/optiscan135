"""Read a usbtrace log and print it as scanner operations.

    python tools/vendor/tracelog.py LOG                 # condensed timeline
    python tools/vendor/tracelog.py LOG --from 0 --to 5 # only that time window, seconds
    python tools/vendor/tracelog.py LOG --regs          # every register write, one per line
    python tools/vendor/tracelog.py LOG --bulk-out DIR  # save each bulk OUT payload to DIR

Operations, decoded per docs/protocol.md:
    W reg=val ...     register writes (wValue 0x83 / 0x183)
    R reg=val         register read (wValue 0x8e / 0x18e)
    GPIO=val          wValue 0x8a
    SETUP <8 bytes>   bulk transfer descriptor (wValue 0x82)
    END idx           wValue 0x8c: at idx 10 and 13 the switch of the clocks (docs/protocol/chip.md), not the end of an access
    BULK IN/OUT n     bulk data
Consecutive repeats of the same line are folded into "xN".
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

_KV = re.compile(r"(\w+)=(\S*)")


def parse(path: Path):
    for line in path.read_text().splitlines():
        parts = line.split(" ", 3)
        if len(parts) < 3 or not parts[0].startswith("t="):
            continue
        t = float(parts[0][2:])
        kind = parts[1]
        if kind == "NOTE":
            yield t, "NOTE", {"text": line.split(" ", 2)[2]}
            continue
        fields = dict(_KV.findall(line))
        fields["dir"] = parts[2]
        yield t, kind, fields


def describe(kind: str, f: dict) -> str:
    if kind == "NOTE":
        return f"# {f['text']}"
    if kind in ("BULK", "ASYNC"):
        return f"{kind} {f['dir']} pipe={f['pipe']} len={f['len']}"
    val, idx, data = int(f["val"], 16), int(f["idx"], 16), bytes.fromhex(f.get("data", ""))
    ext = 0x100 if val & 0x100 else 0
    base = val & 0xFF
    if f["dir"] == "OUT":
        if base == 0x83:
            pairs = [f"{ext | data[i]:03x}={data[i + 1]:02x}" for i in range(0, len(data) - 1, 2)]
            return "W " + " ".join(pairs)
        if base == 0x82:
            return f"SETUP idx={idx:04x} {data.hex()}"
        if base == 0x8C:
            return f"END idx={idx:04x} {data.hex()}"
        return f"OUT val={val:04x} idx={idx:04x} {data.hex()}"
    if base == 0x8E and len(data) == 2:
        return f"R {ext | (idx >> 8):03x}={data[0]:02x}"
    if base == 0x8A:
        return f"GPIO idx={idx:04x} ={data.hex()}"
    return f"IN val={val:04x} idx={idx:04x} {data.hex()}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("log", type=Path)
    ap.add_argument("--from", dest="t0", type=float, default=0.0)
    ap.add_argument("--to", dest="t1", type=float, default=float("inf"))
    ap.add_argument("--regs", action="store_true")
    ap.add_argument("--bulk-out", type=Path)
    ap.add_argument("--gap", type=float, default=1.0, help="mark pauses longer than this")
    args = ap.parse_args()

    events = [(t, k, f) for t, k, f in parse(args.log) if args.t0 <= t <= args.t1]

    if args.bulk_out:
        args.bulk_out.mkdir(parents=True, exist_ok=True)
        blob = Path(str(args.log) + ".bulk").open("rb")
        n = 0
        for t, kind, f in events:
            if kind == "BULK" and f["dir"] == "OUT" and f["off"] != "-":
                blob.seek(int(f["off"]))
                out = args.bulk_out / f"out-{n:02d}-t{t:09.3f}-{f['len']}.bin"
                out.write_bytes(blob.read(int(f["len"])))
                n += 1
        print(f"{n} payloads written to {args.bulk_out}")
        return 0

    if args.regs:
        for t, kind, f in events:
            if kind == "CTL" and f["dir"] == "OUT" and int(f["val"], 16) & 0xFF == 0x83:
                data = bytes.fromhex(f["data"])
                ext = 0x100 if int(f["val"], 16) & 0x100 else 0
                for i in range(0, len(data) - 1, 2):
                    print(f"{t:10.3f} {ext | data[i]:03x} {data[i + 1]:02x}")
        return 0

    prev_text, prev_t, first_t, count = None, None, None, 0

    def flush():
        if prev_text is not None:
            suffix = f"  x{count} (to {prev_t:.3f})" if count > 1 else ""
            print(f"{first_t:10.3f}  {prev_text}{suffix}")

    last_t = None
    for t, kind, f in events:
        text = describe(kind, f)
        key = text
        if last_t is not None and t - last_t > args.gap:
            flush()
            prev_text, count = None, 0
            print(f"{'':10}  ... {t - last_t:.1f} s")
        if key == prev_text:
            count += 1
        else:
            flush()
            prev_text, first_t, count = key, t, 1
        prev_t = last_t = t
    flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
