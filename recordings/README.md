# Owners' recordings

USB traffic of OpticFilm scanners that their owners recorded with Scanner Tester (`tools/tester/`) or the 135i kit
(`tools/collect135i/`, removed on 2026-12-22, in git history), published with their agreement. The drivers for these models were written from them, and the
tests replay them (`tests/helpers/owners.py`).

| Folder | Scanner | Owner | Programs recorded |
|---|---|---|---|
| `135i-schabert68/` | OpticFilm 135i | schabert68 | QuickScan Plus; OptiScan's own driver (`run3/`, `run4/`) |
| `135i-alfonscarpio/` | OpticFilm 135i | alfonscarpio | QuickScan Plus, VueScan |
| `135i-jlwilliamsomaha/` | OpticFilm 135i | jlwilliamsomaha | QuickScan Plus |
| `8200i-banenaa/` | OpticFilm 8200i Ai | banenaa (issue 15) | VueScan on Windows and Mac; OptiScan's own driver (`own-driver/`, `driver-20261221/`) |
| `8200i-allaguna/` | OpticFilm 8200i SE | AlLaguna (issue 16) | OptiScan's own driver, on Windows |

What is here: the logs (`usb-*.log`, the usbtrace format, `tools/usbtrace/README.md`), the program's own summary of
each (`*.program.txt`), the tester's `state.json` and `report.md` with the owner's notes, and the step files of our
own driver (`start.json`, `load.json`, ...).

What is not: pictures and image data. The bulk data beside each log (`*.log.bulk`) holds the scanned lines, so it
stays out; the tests that need it run only where the full archives are (`local/owners/`, not in git) and skip
elsewhere.

To read a log: `python3 tools/vendor/tracelog.py <log>` prints it as register writes and reads. What the requests mean is in
[docs/protocol/chip.md](../docs/protocol/chip.md#transport), and the steps are in
[docs/how-to.md](../docs/how-to.md#read-the-log-of-a-step-or-a-usb-recording).

Which unit is which, and what differs between them: `docs/protocol.md`, "The 135i's own sequences" and "Pins that
differ from one 135i to another".
