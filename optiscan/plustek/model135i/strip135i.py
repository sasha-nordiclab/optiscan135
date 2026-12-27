"""The editor's scan of a strip on an OpticFilm 135i as one command, for the scanner tester (tools/tester/drive.py).

The editor makes the calls of optiscan/plustek/model135i/driver135i.py one by one while the holder waits inside. Here a whole round is one
call, with the holder home at its end, so that an owner starts it with one button and nothing waits in between:

- "preview": the pass at 300 dpi to the far end, then the holder home without a scan;
- "frames": the preview, then frame 5 at exposure 2 and frame 2 at exposures 1 and 2 on the way back: passes backward and
  forward, the crossings between them, the turns, two exposures laid on each other;
- "six": the preview, then all six frames at exposure 1 in one row of passes backward, with no crossing between them;
- "sweeps": the preview, then frame 5 at exposures 1, 2 and 4 (back, forward, back) and frame 2 after a crossing: OptiScan;
- "infrared": the preview, whose calibration takes the white lines of the infrared light too, then frame 5 in colour
  and by that light alone at 1800 lines an inch;
- "cancel": the preview ended a quarter into its pass, as the editor's Stop does it: the chip brings the holder home.

The calls, the plan of the passes (framescan.from_where), the fast moves and the files are the editor's. Each round is one
run of passes, so each needs the holder loaded afresh. The rounds preview,
frames, infrared and cancel ran on an owner's 135i on 2026-12-21; the plan of the passes was changed after it
(framescan.ahead_of), and with it frames, six and sweeps ran there on 2026-12-22."""

from __future__ import annotations

import json
import time
from pathlib import Path

from optiscan.core import runlog
from optiscan.film import frames
from optiscan.plustek.chip import moves
from optiscan.plustek.driver import Stopped
from optiscan.plustek.sequences import framescan

from . import of135i
from .driver135i import Driver135i

ROUNDS = ("preview", "frames", "six", "sweeps", "infrared", "cancel")
SWEEPS = {"frames": ((2, (1, 2)), (5, (2,))), "six": tuple((n, (1,)) for n in range(1, 7)),
          "sweeps": ((2, (1,)), (5, (1, 2, 4))), "infrared": ((5, (1,)),)}  # (frame of the strip, its exposures)
INFRARED_DPI = 1800
MARGIN = 130   # lines of 3600 dpi around a frame's window
STOP_AT = 0.25


def plan(round_: str, position: int) -> list:
    """The passes of a round for a holder that stands at line `position` after the preview."""
    wanted = []
    for number, sweep in SWEEPS[round_]:
        y0, y1 = frames.WINDOWS[number - 1][:2]
        wanted.append({"number": number, "first_line": y0 - MARGIN, "lines": y1 - y0 + 2 * MARGIN, "sweep": list(sweep)})
    return framescan.from_where(wanted, position, infrared=INFRARED_DPI if round_ == "infrared" else None)


def run(io, round_: str, out: Path, on_part=None, cancelled=None, sleep=time.sleep, clock=time.monotonic) -> dict:
    """One round into `out`: preview/, frames/, the log and strip.json. `on_part(part)`: how much of the round is done,
    0 to 1. `cancelled()` true: the pass under way is ended and the holder brought home. Returns what strip.json holds;
    raises driver.Refused when nothing was sent, driver.Stopped when the scanner did not answer as expected, and a USB
    error, a full disk or whatever else ended the round as it is: "stopped" of strip.json says which in every case."""
    out = Path(out)
    ask = {"now": 0, "parts": 1 if round_ in ("preview", "cancel") else 2, "wished": False, "purpose": False}
    driver = None

    def report(event: dict) -> None:
        if event.get("step") != "scan" or event.get("event") != "data":
            return
        part = event["got"] / event["total"]
        if on_part:
            on_part((ask["now"] + part) / ask["parts"])
        if cancelled and cancelled():
            ask["wished"] = True
        elif round_ == "cancel" and part >= STOP_AT:
            ask["purpose"] = True
        if ask["wished"] or ask["purpose"]:
            driver.cancel()

    if round_ not in ROUNDS:
        raise ValueError(f"no round {round_!r}")
    driver = Driver135i.over(io, report=report, sleep=sleep, clock=clock)
    driver._adopt()
    driver._folder = lambda: out                      # the log beside the files, not in a folder of its own
    driver.infrared_separate = round_ == "infrared"
    result = {"model": io.model.name, "written": runlog.written_by(), "round": round_, "before": of135i.read_state(io), "passes": [], "cancelled": ""}
    t0, error = clock(), None
    try:
        with moves.chosen(fine=False):  # the vendor's half steps, as the application's setting starts (app/scanning/scanner.py)
            try:
                r = driver.strip_preview(out / "preview")
                result.update(preview_lines=r["lines"], position=driver.strip_position)
                ask["now"] = 1
                if round_ in SWEEPS:
                    result["passes"] = plan(round_, driver.strip_position)
                    r = driver.strip_frames(out / "frames", result["passes"])
                    result.update(frame_lines=r["lines"], of_frame_lines=r["of_lines"])
            finally:
                if driver.strip_open:  # the round "preview", or a plan that was refused: the holder waits at the far end
                    driver.strip_home()
    except Stopped as e:
        if e.cancelled and e.home:
            result["cancelled"] = "ended at the person's wish" if ask["wished"] else "ended on purpose" if ask["purpose"] else e.reason
            result["lines_read"] = e.lines
        else:
            error = e
    except Exception as e:
        error = e
    finally:
        driver.close()
        io.step = None
        result["seconds"] = round(clock() - t0, 1)
        try:
            result["after"] = of135i.read_state(io)
            result["stage_after"], result["why_after"] = of135i.stage(result["after"])
        except Exception as e:  # the scanner gone: the files still say what happened
            result["after"], result["stage_after"] = {"error": str(e)}, None
        result["stopped"] = (str(error) or type(error).__name__) if error else None
        if out.is_dir():
            (out / "strip.json").write_text(json.dumps(result, indent=1))
    if error:
        error.stage_after = result["stage_after"]
        raise error
    return result
