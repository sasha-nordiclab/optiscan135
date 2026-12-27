# Recordings of the vendor's program

USB traffic between Plustek's QuickScan Plus on macOS and the author's OpticFilm 135 (`07b3:1422`), recorded with
[`tools/usbtrace/`](../tools/usbtrace/README.md). The sequences of the 135's driver follow these, and the tests replay
them. The recordings of owners' scanners (135i, 8200i) are in [`recordings/`](../recordings/README.md).

These are logs of what was sent and received. No file of Plustek's software is here, and no raw scan data: the logs have
its length, the data itself (1.1 GB a pass) is not in the repository. The one picture shows the holder's leading edge.

| Folder | What was done | What is in it | Tests that replay it |
|---|---|---|---|
| `2026-12-06-usbtrace-3600/` | program started, holder pushed in, one scan at 3600 dpi 48-bit, program quit | `usb.log`, `bulk-out/` (the 17 tables sent), `scan-head-preview.png` (the holder's leading edge) | `test_init.py`, `test_shading.py`, `test_start.py`, `test_load.py`, `test_calibrate.py`, `test_scan.py`, `test_session.py`, `test_quit.py` |
| `2026-12-07-full-strip-3600/` | the same with a colour negative, scanned in the program's positive mode | `usb.log`, `bulk-out/` (17 tables) | `test_start.py`, `test_load.py`, `test_calibrate.py`, `test_scan.py`, `test_session.py`, `test_quit.py` |
| `2026-12-07-no-holder-start/` | scanner just powered on, no holder, program started, left about ten seconds, quit | `usb.log` | `test_start.py` |
| `2026-12-07-relaunch/` | started with a holder and quit; holder taken out with power on; started again | `1-holder.log`, `2-holder-removed.log` (the motor whined; the scanner was switched off) | `test_start.py` |
| `2026-12-06-vendor-scan/` | register dumps written by Plustek's driver itself during a scan, not a USB log | three `RegInfo_MASTER_*.txt` files | none; read with `tools/vendor/regdump.py` |

The tests are in `tests/driver/`.

## Reading a log

A line is one USB transfer, with the time in seconds from the start: a control transfer with its values and data, or a
bulk transfer with its length. `NOTE` lines tell of calls without data. The format:
[`tools/usbtrace/README.md`](../tools/usbtrace/README.md).
To read a log as register writes, reads and data:

```bash
python3 tools/vendor/tracelog.py captures/2026-12-06-usbtrace-3600/usb.log --from 0 --to 5
```

What the registers and transfers mean: [docs/protocol.md](../docs/protocol.md). The playback in the tests leaves out the
requests to the scanner's flash memory, the interrupt endpoint and failed transfers (`tests/helpers/trace_io.py`).
