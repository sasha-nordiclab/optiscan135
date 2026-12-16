"""Command line: python -m optiscan status | init | start | eject | load | calibrate | prescan | scan | quit | session |
frames | meter, the trials sweep | frametest | backtest | speedtest | steptest | movetest, and oneway (a strip with
no idle move of the holder: run_oneway; not run on the scanner)

`status` only reads. `init` writes the vendor's start-up register block and the
idle values of reg 0x02/0x03; it starts neither the motor nor a scan. `start` is
the vendor driver's whole cold start (optiscan/start.py): with a holder at the slot
it runs the transport motor for about 1.7 s, without one nothing moves. `load`
is the vendor's holder load (optiscan/load.py): it waits for the holder to be
pushed in, then makes two moves of about 1.7 and 1.1 s. `calibrate` is the
vendor's front-end calibration after the load (optiscan/calibrate.py): lamp on,
five single-line scans with motor power off, lamp off; the lines it read are
saved under local/captures/. `scan` is the vendor's whole scan after the load
(optiscan/scan.py): that calibration, 128 dark and 128 white lines with motor
power off, then the pass over the whole holder at 3600 dpi (the transport
motor runs for about 200 s) and the return of the holder (about 15 s). The
image data goes to pass.raw (1.1 GB) and the six windows of the holder to
frame-1.tif ... frame-6.tif (optiscan/frames.py). The pass is made in eighth
steps, which the vendor does not do (quieter motor, same frames; optiscan/scan.py);
`--half-steps` gives the vendor's pass. So are the fast holder moves of `start`,
`load`, `quit`, the move to a frame and the return after a pass (optiscan/moves.py);
the global `--half-step-moves`, before the command, gives the vendor's. After a scan that ended well
`scan` goes on with `quit` (optiscan/quit.py): one move of about 0.9 s brings the
holder out and the scanner goes to standby; `scan --keep` leaves that out.
`session` is `start`, `load`, `scan` and `quit` in one go. `frames` cuts a
stored pass again and does not touch the scanner. `prescan` is a scan at 300
dpi and the vendor's exposure that leaves the holder inside and then says the
longest exposure the film can take (optiscan/meter.py); `meter` does that for a
stored pass. `scan --after-pass` and `prescan --after-pass` start from the
state a pass leaves instead of the one the load leaves: not seen in a
recording; `scan --after-pass` ran on the scanner (2026-12-07 with --plan,
2026-12-08 a whole pass), `prescan --after-pass` has not.

`init` and `start` write nothing unless the scanner was just powered on; `init`
also needs a holder at the slot. `load` writes nothing unless the scanner is as
`start` leaves it with a holder in, `calibrate` and `scan` unless it is as `load`
leaves it. All but `frames` refuse to run while the vendor application has the
scanner.
"""

from __future__ import annotations

import argparse
import json
import math
import mmap
import sys
import time

import usb.core

from . import __version__
from . import init as init_seq
from pathlib import Path

from . import backtest, calibrate, detect, frames, framescan, frametest, load, meter, models, moves, movetest, of8300i, preview, quit, scan, session, speedtest, start, steptest, sweep, tiff, widescan
from .driver import STATUS_REGS, Driver, Refused, ScanOptions, Stopped, collect, vendor_app_running
from .sequence import Aborted
from .tables import BASE_REGS, EXT_REGS
from .usbio import LibusbNotFound, ProtocolError, ScannerNotFound, UsbIo, why_not_writable

def _vendor_app_running() -> bool:
    return vendor_app_running()


def run_init(io: UsbIo) -> dict:
    """Send the init block, read every written register back, go to idle."""
    before = {r: io.read_reg(r) for r in STATUS_REGS}
    for t in init_seq.init_transfers():
        io.control_out(t.value, t.index, t.data)
    readback = {reg: io.read_reg(reg) for reg, _ in (*BASE_REGS, *EXT_REGS)}
    differ = [
        (reg, want, readback[reg])
        for reg, want in (*BASE_REGS, *EXT_REGS)
        if readback[reg] != want
    ]
    if io.read_reg(0x101) & start.MOTORENB:
        for t in start.emergency_stop(io.read_reg(0x02)):
            io.control_out(*t)
    else:
        for t in init_seq.idle_transfers():
            io.control_out(t.value, t.index, t.data)
    # reg 0x101 must stay put: a changing value would mean something moves
    polls = []
    for _ in range(20):
        polls.append(io.read_reg(0x101))
        time.sleep(0.1)
    after = {r: io.read_reg(r) for r in (*STATUS_REGS, 0x02, 0x03)}
    return {
        "before": before,
        "written": len(BASE_REGS) + len(EXT_REGS),
        "differ": differ,
        "reg101_during_2s": sorted(set(polls)),
        "after": after,
    }


def _hx(d: dict) -> str:
    return " ".join(f"{k:03x}={v:02x}" for k, v in d.items())


def _refused(e: Refused) -> int:
    """What a command prints when the driver sent nothing, and its code."""
    if e.kind == "model":
        print(e, file=sys.stderr)
        return 5
    print(f"nothing sent: {e}", file=sys.stderr)
    return 8 if e.kind == "no_signal" else 7


def run_start(io: UsbIo) -> int:
    def report(e: dict) -> None:
        if e["event"] == "state":
            print("before: gpio=%02x 001=%02x 003=%02x 101=%02x" % e["state"])

    try:
        r = Driver.over(io, report=report).start()
    except Refused as e:
        return _refused(e)
    except Stopped as e:
        print(f"stopped: {e}", file=sys.stderr)
        print(_status_trail(e.status), file=sys.stderr)
        print("switch the scanner off and on before the next try", file=sys.stderr)
        return 5
    if r["holder"]:
        if r["beyond_home"]:
            print("the holder was deeper in than the home sensor (reg 0x101 read d0 there)")
        print(
            f"holder at the slot: start-up move took {r['move_seconds']:.3f} s "
            f"(vendor traces: {start.VENDOR_MOVE_SECONDS} s)"
        )
    else:
        print("no holder at the slot: no move, as the vendor driver")
    print(_status_trail(r["status"]))
    print("after:  " + _hx(r["after"]))
    print("interrupt endpoint: " + (" ".join(f"{b:02x}" for b in r["interrupt"]) or "nothing waiting"))
    return 0


def _status_trail(status) -> str:
    return "reg 0x101: " + "  ".join(f"{v:02x} ({where})" for where, v in status)


def run_load(io: UsbIo, wait_seconds: float) -> int:
    def report(e: dict) -> None:
        if e["event"] == "waiting":
            print(f"push the holder in until it stops (waiting {wait_seconds:.0f} s for the scanner's signal)")

    try:
        r = Driver.over(io, report=report).load(wait_seconds)
    except Refused as e:
        return _refused(e)
    except Stopped as e:
        print(f"stopped: {e}", file=sys.stderr)
        if e.status is not None:
            print(_status_trail(e.status), file=sys.stderr)
        print("switch the scanner off and on before the next try", file=sys.stderr)
        return 5
    print(
        "forward %.3f s (vendor %.3f), back %.3f s (vendor %.2f), sensor back after %.3f s"
        % (r["forward_seconds"], load.FORWARD_SECONDS, r["back_seconds"], load.BACK_SECONDS,
           r["sensor_back_seconds"])
    )
    print(_status_trail(r["status"]))
    print("after:  " + _hx(r["after"]))
    return 0


def _percents(text: str) -> tuple:
    try:
        values = tuple(int(v) for v in text.split(","))
        if len(values) != 3:
            raise ValueError
        calibrate.exposure_registers(values)
    except (ValueError, IndexError, TypeError):
        raise argparse.ArgumentTypeError("three numbers from 1 to 100, e.g. 100,50,100")
    return values


def _numbers(text: str) -> tuple:
    try:
        return tuple(int(v) for v in text.split(","))
    except ValueError:
        raise argparse.ArgumentTypeError("whole numbers with commas between, e.g. 2,2,4,4")


def _exposure(text: str):
    """An exposure of the command line: 2, or a number in between as 2.5."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("a number, e.g. 2 or 2.5")
    if not math.isfinite(value):
        raise argparse.ArgumentTypeError("a number, e.g. 2 or 2.5")
    return int(value) if value == int(value) else value


def _exposures(text: str) -> tuple:
    return tuple(_exposure(v) for v in text.split(","))


def _triple(text: str) -> tuple:
    values = _numbers(text)
    if len(values) != 3:
        raise argparse.ArgumentTypeError("three numbers, e.g. 0,0,0")
    return values


def run_calibrate(io: UsbIo, out: Path, sensor_speed: int = 2, channel_exposure=None, no_holder: bool = False) -> int:
    rq = start.BREQUEST
    regs = calibrate.NO_HOLDER_REGS if no_holder else calibrate.AFTER_LOAD_REGS
    state = tuple(io.read_reg(reg, rq) for reg in regs)
    reg03, status = io.read_reg(0x03, rq), io.read_reg(0x101, rq)
    reason = (calibrate.no_holder_problem if no_holder else calibrate.after_load_problem)(state, reg03, status)
    if reason:
        print(f"nothing sent: {reason}", file=sys.stderr)
        return 7
    io.join()
    run = calibrate.FrontEnd(io, lamp_on=reg03 == 0x30, sensor_speed=sensor_speed, channel_exposure=channel_exposure)
    run.no_holder = no_holder
    for name, register in zip(("red", "green", "blue"), run.channel_exposure or ()):
        if calibrate.in_readout(register):
            print(f"{name}: register {register} is inside the readout of the line "
                  f"({calibrate.READOUT_COUNTS[0]} to {calibrate.READOUT_COUNTS[1]}), expect a step in the line")
    try:
        r = run.run()
    except Aborted as e:
        print(f"stopped: {e}", file=sys.stderr)
        print(_status_trail(run.status), file=sys.stderr)
        r = None
    out.mkdir(parents=True, exist_ok=True)
    for name, data in run.lines.items():
        (out / (name.replace(",", "").replace(" ", "-") + ".bin")).write_bytes(data)
    print("after:  " + _hx({reg: io.read_reg(reg, rq) for reg in (*calibrate.AFTER_LOAD_REGS, 0x03, 0x101)}))
    print(f"{len(run.lines)} lines saved in {out}")
    if r is None:
        print("switch the scanner off and on before the next try", file=sys.stderr)
        return 5
    print("black at unit gain:  %s at offset 0x80, %s at 0xff -> offsets %s" % (*r["black_unit"], r["pre_offsets"]))
    print("white line:          %s -> gain codes %s" % (r["white"], r["gains"]))
    print("black at that gain:  %s at offset 0x80, %s at 0xff -> offsets %s" % (*r["black_gain"], r["offsets"]))
    if "exposure_ratio" in r:
        want = tuple(round((1 - calibrate.MIN_TG / calibrate.LINE_PERIOD) * p / 100, 3) for p in channel_exposure)
        print("exposure per colour: registers for red, green, blue = %s, expected %s of the vendor's line" % (
            r["exposure_registers"], want))
        print("                     level against the vendor's line along the line, red green blue:")
        parts = r["exposure_sections"]
        for i, part in enumerate(parts):
            print("                     section %d of %d: %.3f %.3f %.3f" % (i + 1, len(parts), *part))
        for c, name in enumerate(("red", "green", "blue")):
            levels = [part[c] for part in parts]
            if max(levels) - min(levels) > 0.03 * max(levels):
                print("                     %s is not even along the line: its pulse is inside the readout" % name)
            elif calibrate.in_readout(r["exposure_registers"][c]):
                print("                     %s is even though its register was expected inside the readout" % name)
    print(_status_trail(r["status"]))
    return 0


def run_frames(raw: Path, out: Path, offset: int = 0, dpi: int | None = None, mirror: bool = False,
               strip: bool = False) -> int:
    """Cut the windows of the holder out of a stored pass. Without `dpi` the
    resolution along the holder is told from the number of lines. `mirror`: the
    pictures of a film that lies the other side up, turned back. `strip`: the
    whole pass as one picture instead of the frames (tools/cut.py cuts it)."""
    width = frames.pass_width(raw)
    line_bytes = width * 6
    size = raw.stat().st_size - offset
    if size < line_bytes:
        print(f"{raw}: no image data", file=sys.stderr)
        return 6
    out.mkdir(parents=True, exist_ok=True)
    with open(raw, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        view = memoryview(m)
        samples = frames.words(view[offset : offset + session.MOST_LINES * line_bytes], width)
        try:
            dpi = dpi or frames.dpi_of(samples, width)
            print(f"{raw}: {frames.line_count(samples, width)} lines of {session.pass_lines(dpi)}, {dpi} dpi"
                  + (f", {width} pixels a line" if width != frames.WIDTH else ""))
            if strip:
                try:
                    saved = [frames.save_strip(samples, out, dpi=dpi, width=width)]
                except ValueError as e:
                    print(f"{raw}: {e}", file=sys.stderr)
                    return 6
            else:
                saved = frames.save(samples, out, dpi=dpi, mirror=mirror, width=width)
        finally:
            samples.release()
            view.release()
    if not saved:
        print("no whole window of the holder in this data", file=sys.stderr)
        return 6
    return 0


def run_meter(raw: Path, out: Path | None = None) -> int:
    """Measure the frames of a stored pass (optiscan/meter.py); with `out` the
    numbers also go to prescan.json there."""
    if raw.stat().st_size < session.LINE_BYTES:
        print(f"{raw}: no image data", file=sys.stderr)
        return 6
    with open(raw, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        view = memoryview(m)
        samples = frames.words(view[: session.MOST_LINES * session.LINE_BYTES])
        try:
            code = _measured(samples, out, raw.parent / meter.WHITE_LINE)
        finally:
            samples.release()
            view.release()
    return code


def _measured(samples, out: Path | None, white_line: Path | None = None) -> int:
    result = meter.measure(samples, white_line=white_line)
    meter.report(result)
    if not result["frames"]:
        return 6
    if out:
        out.mkdir(parents=True, exist_ok=True)
        (out / "prescan.json").write_text(json.dumps(result, indent=1) + "\n")
        if result["dpi"] <= preview.MOST_DPI:
            preview.write(out / "preview.png", samples, result)
            print(f"{out / 'preview.png'}: the frames as they lie in the holder")
        print(f"{out / 'prescan.json'}: the plan for scan --plan (the exposures in it may be changed by hand)")
    return 0


def plan_passes(path: Path, exposures=None) -> list:
    """The passes of a prescan's plan (prescan.json, or its directory), one
    per frame; `exposures` replaces those of the plan."""
    if path.is_dir():
        path = path / "prescan.json"
    passes = [dict(f["pass"]) for f in json.loads(path.read_text())["frames"]]
    if exposures:
        if len(exposures) != len(passes):
            raise ValueError(f"{len(exposures)} exposures for {len(passes)} frames")
        for p, e in zip(passes, exposures):
            p["exposure"] = e
    return passes


def plan_sweeps(path: Path, channel_exposures=None, only=None, ultra: bool = False, repeat: int = 0) -> list:
    """The passes of a prescan's plan for `scan --plan --per-channel`
    (framescan.frame_sweeps): per frame the "sweep" `optiscan meter` wrote into
    its "pass", or the distinct ascending values of `channel_exposures`
    (three numbers) for every frame. `only`: the frames to scan, numbered
    from 1 as in the plan; the others are left out and the numbers kept.
    `ultra` (`scan --plan --ultra`): two forward passes per frame instead, the
    first at the shortest of the frame's exposures per colour (no colour cut
    off: the ordinary pass), the second at blue's; with `repeat` that many
    forward passes at the shortest exposure instead, which no colour is cut
    off in."""
    directory = path if path.is_dir() else path.parent
    if path.is_dir():
        path = path / "prescan.json"
    frames = []
    for n, f in enumerate(json.loads(path.read_text())["frames"], 1):
        p = f["pass"]
        sweep = sorted(set(channel_exposures)) if channel_exposures else p.get("sweep")
        if ultra:
            per_colour = channel_exposures or p.get("channel_exposures")
            sweep = per_colour and ([min(per_colour)] * repeat if repeat else [min(per_colour), per_colour[2]])
        if not sweep:
            raise ValueError(f"frame {n} has no sweep in {path}: run python -m optiscan meter {directory}/pass.raw --out {directory} again")
        frames.append({"first_line": p["first_line"], "lines": p["lines"], "sweep": sweep,
                       **({"pixels": p["pixels"]} if "pixels" in p else {})})
    if only is not None:
        unknown = sorted(set(only) - set(range(1, len(frames) + 1)))
        if unknown or not only:
            raise ValueError(f"the plan has frames 1 to {len(frames)}, not {unknown}")
    return [p for p in framescan.frame_sweeps(frames, forward=ultra) if only is None or p["frame"] in only]


def run_scan_per_channel(io: UsbIo, out: Path, passes: list, after_pass: bool = False, keep: bool = False,
                         mirror: bool = False, sensor_speed: int = 2, average: bool = False) -> int:
    """`scan --plan --per-channel` and `--ultra`: every frame by its group of
    passes (framescan.ChannelPasses; at `sensor_speed` 1 widescan.WideFramePasses,
    which takes the same groups; `average`: frames of 5184 pixels for tools/merge.py),
    then the holder out unless `keep`."""
    frames = len({p["frame"] for p in passes})
    print("%d frames, %d passes, %.1f minutes of passes (moves and returns not counted)"
          % (frames, len(passes), framescan.sweep_seconds(passes) / 60))
    kind = widescan.WideFramePasses if sensor_speed == 1 else framescan.ChannelPasses
    make = lambda io, sink, **more: kind(io, sink, passes, **more)
    code = run_scan_frames(io, out, passes, after_pass, make, mirror, sensor_speed, average)
    if code == 0:
        print(f"next: python3 tools/merge.py {out}")
    return code or (0 if keep else run_quit(io))


def _channel_means(level) -> list:
    return [round(sum(level[c::3]) / len(level[c::3]), 1) for c in range(3)]


def run_scan_frames(io: UsbIo, out: Path, passes: list, after_pass: bool = False, make=framescan.FramePasses,
                    mirror: bool = False, sensor_speed: int = 2, average: bool = False) -> int:
    """The scan frame by frame (optiscan/framescan.py): frame-N.raw for every
    pass of the plan, and frame-N.tif where the plan says which pixels are
    the picture. `make(io, sink, lamp_on=, after_pass=)` builds the run.
    `sensor_speed` 1: the passes of optiscan/widescan.py, lines of 10368 pixels;
    what the sensor gives goes to frame-N-sensor.raw and
    optiscan/picture/wide.py makes frame-N.raw of it: with `average` the two
    rows averaged into lines of 5184 pixels and frame-N-sensor.raw removed."""
    wide_run = sensor_speed == 1
    line_bytes = widescan.LINE_BYTES if wide_run else session.LINE_BYTES
    raw_name = "frame-%d-sensor.raw" if wide_run else "frame-%d.raw"
    rq = start.BREQUEST
    state = tuple(io.read_reg(reg, rq) for reg in calibrate.AFTER_LOAD_REGS)
    reg03, status = io.read_reg(0x03, rq), io.read_reg(0x101, rq)
    problem = calibrate.after_pass_problem if after_pass else calibrate.after_load_problem
    reason = problem(state, reg03, status)
    if reason:
        print(f"nothing sent: {reason}", file=sys.stderr)
        return 7
    io.join()
    files = []  # opened once the run is made: a run its arguments refuse leaves nothing behind
    got = [0] * len(passes)
    r = None

    def sink(number: int, data: bytes) -> None:
        files[number].write(data)
        total = passes[number]["lines"] * line_bytes
        before, got[number] = got[number], got[number] + len(data)
        if got[number] * 10 // total != before * 10 // total:
            print(f"frame {number + 1}: {got[number] * 100 // total} %", flush=True)

    if make is framescan.FramePasses:
        kind = widescan.WideFramePasses if wide_run else framescan.FramePasses
        make = lambda io, sink, **more: kind(io, sink, passes, **more)
    try:
        run = make(io, sink, lamp_on=reg03 == 0x30, after_pass=after_pass)
    except ValueError as e:
        print(f"nothing sent: {e}", file=sys.stderr)
        return 7
    out.mkdir(parents=True, exist_ok=True)
    files = [open(out / (raw_name % n), "wb") for n in range(1, len(passes) + 1)]
    try:
        r = run.run()
    except Aborted as e:
        print(f"stopped: {e}", file=sys.stderr)
        print(_status_trail(run.status), file=sys.stderr)
    finally:
        for f in files:
            f.close()
    for name, data in {**run.lines, **run.blocks}.items():
        (out / (name.replace(",", "").replace(" ", "-") + ".bin")).write_bytes(data)
    print("after:  " + _hx({reg: io.read_reg(reg, rq) for reg in (*calibrate.AFTER_LOAD_REGS, 0x03, 0x101)}))
    if r is None:
        print("switch the scanner off and on before the next try; if the holder is not at the slot afterwards, start brings it out", file=sys.stderr)
        return 5
    print("gain codes %s, offsets %s for the dark lines and %s for the passes" % (r["gains"], r["dark_offsets"], r["scan_offsets"]))
    if wide_run:
        _still_report(r)
        (out / "sensor.json").write_text(json.dumps(widescan.info(run), indent=1) + "\n")
        levels = {"gains": list(r["gains"]), "table_level": list(scan.FLAT[1]), "sensor_speed": 1, "averaged": average}
        from .picture import wide  # numpy is not needed for the rest of the driver
    else:
        _dark_report(r)
        levels = {
            "gains": list(r["gains"]), "white": _channel_means(r["white_lines"]),
            "dark": {n: _channel_means(d) for n, d in r["dark_by_exposure"].items()},
            "table_level": list(scan.FLAT[1]),
        }
    (out / "passes.json").write_text(json.dumps({"passes": passes, "done": r["passes"], **levels}, indent=1) + "\n")
    for number, (p, d) in enumerate(zip(passes, r["passes"]), 1):
        if p.get("here") or p.get("stay") or p.get("reverse"):  # optiscan/backtest.py's passes
            print("frame %d: exposure %g, %s, %s, pass %.1f s, %s" % (
                number, p["exposure"], "backwards" if p.get("reverse") else "forwards",
                "from where the pass before stopped" if p.get("here") else "move %.1f s" % d["move_seconds"], d["pass_seconds"],
                "stopped after %.1f s with reg 0x101 = %02x" % (d["stop_seconds"], d["status_after"]) if p.get("stay")
                else "holder back %.1f s after the last data" % d["return_seconds"]))
        else:
            print("frame %d: exposure %g, move %.1f s, pass %.1f s, holder back %.1f s after the last data"
                  % (number, p["exposure"], d["move_seconds"], d["pass_seconds"], d["return_seconds"]))
        if wide_run:
            wide.develop(out, sensor=raw_name % number, out=f"frame-{number}.raw", exposure=p["exposure"], average=average)
            if average:
                (out / (raw_name % number)).unlink()
        if "pixels" in p:
            frame_tiff(out / f"frame-{number}.raw", out / f"frame-{number}.tif", p, mirror)
    return 0


def run_frametest(io: UsbIo, out: Path, exposures, first_line: int, lines: int, gains, after_pass: bool = False) -> int:
    """The trial of optiscan/frametest.py: frame-N.raw is pass N."""
    make = lambda io, sink, **more: frametest.FrameTest(io, sink, exposures, first_line, lines, gains, **more)
    code = run_scan_frames(io, out, frametest.passes(exposures, first_line, lines), after_pass, make)
    if code == 0:
        print(f"next: python3 tools/frametest.py {out}")
    return code


def run_speedtest(io: UsbIo, out: Path, first_line: int, lines: int) -> int:
    """The trial of optiscan/speedtest.py: frame-1.raw is the pass at sensor speed 1 (lines of
    62208 bytes), frame-2.raw the pass at speed 2 (31104)."""
    rq = start.BREQUEST
    state = tuple(io.read_reg(reg, rq) for reg in calibrate.AFTER_LOAD_REGS)
    reg03, status = io.read_reg(0x03, rq), io.read_reg(0x101, rq)
    reason = calibrate.after_load_problem(state, reg03, status)
    if reason:
        print(f"nothing sent: {reason}", file=sys.stderr)
        return 7
    io.join()
    try:
        plan = speedtest.passes(first_line, lines)
    except ValueError as e:
        print(f"nothing sent: {e}", file=sys.stderr)
        return 7
    files = []  # opened once the run is made
    got = [0] * len(plan)
    r = None

    def sink(number: int, data: bytes) -> None:
        files[number].write(data)
        total = plan[number]["lines"] * speedtest.line_bytes(plan[number]["sensor_speed"])
        before, got[number] = got[number], got[number] + len(data)
        if got[number] * 10 // total != before * 10 // total:
            print(f"frame {number + 1}: {got[number] * 100 // total} %", flush=True)

    try:
        run = speedtest.SpeedTest(io, sink, first_line, lines, lamp_on=reg03 == 0x30)
    except ValueError as e:
        print(f"nothing sent: {e}", file=sys.stderr)
        return 7
    out.mkdir(parents=True, exist_ok=True)
    files = [open(out / f"frame-{n}.raw", "wb") for n in range(1, len(plan) + 1)]
    try:
        r = run.run()
    except Aborted as e:
        print(f"stopped: {e}", file=sys.stderr)
        print(_status_trail(run.status), file=sys.stderr)
    finally:
        for f in files:
            f.close()
    for name, data in {**run.lines, **run.blocks}.items():
        (out / (name.replace(",", "").replace(" ", "-") + ".bin")).write_bytes(data)
    print("after:  " + _hx({reg: io.read_reg(reg, rq) for reg in (*calibrate.AFTER_LOAD_REGS, 0x03, 0x101)}))
    if r is None:
        print("switch the scanner off and on before the next try; if the holder is not at the slot afterwards, start brings it out", file=sys.stderr)
        return 5
    print("gain codes %s, offsets %s for the passes" % (r["gains"], r["pass_offsets"]))
    (out / "passes.json").write_text(json.dumps({
        "passes": plan, "done": r["passes"], "gains": list(r["gains"]), "white": list(r["white"]),
        "offsets": list(r["pass_offsets"]), "line_pixels": [session.SPEED1_LINE_PIXELS, session.LINE_PIXELS],
    }, indent=1) + "\n")
    for number, (p, d) in enumerate(zip(plan, r["passes"]), 1):
        print("frame %d: sensor speed %d, move %.1f s, pass %.1f s, holder back %.1f s after the last data"
              % (number, p["sensor_speed"], d["move_seconds"], d["pass_seconds"], d["return_seconds"]))
    print(f"next: python3 tools/speedtest.py {out}")
    return 0


def run_backtest(io: UsbIo, out: Path, first_line: int, lines: int, exposure: int, after_pass: bool = False,
                 sweeps=None, pause: float = 0.0) -> int:
    """The trial of optiscan/backtest.py: frame-1.raw is the forward pass, frame-2.raw the backward one;
    with `sweeps` (exposures) frame-N.raw is pass N, forward and backward in turn."""
    make = lambda io, sink, **more: backtest.BackTest(io, sink, first_line, lines, exposure, exposures=sweeps, pause=pause, **more)
    plan = backtest.passes(first_line, lines, exposure) if sweeps is None else backtest.sweeps(sweeps, first_line, lines)
    code = run_scan_frames(io, out, plan, after_pass, make)
    if code == 0:
        print(f"next: python3 tools/backtest.py {out}")
    return code


def run_sweep(io: UsbIo, out: Path, gain_sets, periods, no_holder: bool = False) -> int:
    """The trial of optiscan/sweep.py: one .bin of 128 lines per block and
    sweep.json."""
    rq = start.BREQUEST
    regs = calibrate.NO_HOLDER_REGS if no_holder else calibrate.AFTER_LOAD_REGS
    state = tuple(io.read_reg(reg, rq) for reg in regs)
    reg03, status = io.read_reg(0x03, rq), io.read_reg(0x101, rq)
    reason = (calibrate.no_holder_problem if no_holder else calibrate.after_load_problem)(state, reg03, status)
    if reason:
        print(f"nothing sent: {reason}", file=sys.stderr)
        return 7
    io.join()
    run = sweep.Sweep(io, gain_sets, periods, lamp_on=reg03 == 0x30)
    run.no_holder = no_holder
    try:
        r = run.run()
    except Aborted as e:
        print(f"stopped: {e}", file=sys.stderr)
        print(_status_trail(run.status), file=sys.stderr)
        r = None
    out.mkdir(parents=True, exist_ok=True)
    for name, data in run.blocks.items():
        (out / (name.replace(" ", "-") + ".bin")).write_bytes(data)
    print("after:  " + _hx({reg: io.read_reg(reg, rq) for reg in (*calibrate.AFTER_LOAD_REGS, 0x03, 0x101)}))
    print(f"{len(run.blocks)} blocks saved in {out}")
    if r is None:
        print("switch the scanner off and on before the next try", file=sys.stderr)
        return 5
    (out / "sweep.json").write_text(json.dumps({"rounds": r["rounds"]}, indent=1) + "\n")
    for round_ in r["rounds"]:
        print("gain codes %s: offsets %s, white line at unit gain %s" % (round_["gains"], round_["offsets"], round_["white"]))
        for b in round_["blocks"]:
            print("  %-34s %.2f s (%.2f if the line period held)" % (b["name"], b["seconds"], 0.7168 * b["period"] / 100))
    print(f"next: python3 tools/sweep.py {out}")
    return 0


def frame_tiff(raw: Path, path: Path, p: dict, mirror: bool = False) -> None:
    """The picture of one frame's pass: all its lines, the pixels of the
    plan, the three colours brought to the same line."""
    with open(raw, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        view = memoryview(m)
        wide = frames.pass_width(raw)  # the plan's pixels are those of a line of 5184
        k = wide // frames.WIDTH
        samples = frames.words(view, wide)
        try:
            width = frames.line_count(samples, wide) - frames.SHIFT[0]
            y0, y1 = (y * k for y in p["pixels"])
            height = (y1 - y0) // frames.picture_steps(frames.DPI, wide)[0]
            tiff.write(path, width, height, frames.rows(samples, 0, width, y0, y1, mirror=mirror, width=wide), frames.DPI)
            print(f"{path}: {width} x {height}, lines from {p['first_line']} of a whole pass" + (", mirrored" if mirror else ""))
        finally:
            samples.release()
            view.release()


def run_scan_frames_and_eject(io: UsbIo, out: Path, passes: list, after_pass: bool = False, mirror: bool = False,
                              sensor_speed: int = 2, average: bool = False) -> int:
    return run_scan_frames(io, out, passes, after_pass, mirror=mirror, sensor_speed=sensor_speed, average=average) or run_quit(io)


def run_prescan(io: UsbIo, out: Path, after_pass: bool = False) -> int:
    """A quick pass at 300 dpi and the vendor's exposure with the default
    levels, the holder left inside, then the measure of its frames."""
    code = run_scan(io, out, scan.HALF, scan.FLAT, 1, meter.PRESCAN_DPI, after_pass=after_pass)
    if code:
        return code
    code = run_meter(out / "pass.raw", out)
    if code == 0:
        print("the holder is inside; next: scan --after-pass --plan %s (frame by frame, run on the scanner once) or scan --after-pass --exposure N (one pass, run on the scanner once)" % out)
    return code


def run_oneway(io: UsbIo, out: Path, only=None, single: bool = False, after_pass: bool = False, keep: bool = False,
               preview_only: bool = False) -> int:
    """`oneway`: a strip with no idle move of the holder (optiscan/framescan.py strip_preview, from_far_end; written
    and run on the scanner 2026-12-12). One calibration with both rows of the sensor; the preview at 300 dpi
    forward, the holder left at the far end; the frames measured (as `prescan` does); their passes from there, the
    first exposures backward, the further ones (`single`: none) forward and backward in turn; the chip brings the
    holder home after the last. The way from the far end to the last frame, and a frame left out between two that
    are scanned, are crossed by passes at 300 dpi (framescan.from_where; written 2026-12-12 after those runs, not
    run on the scanner). `only`: the frames to scan, numbered as the preview finds them. `preview_only`: the
    preview, then the holder home. Whatever goes wrong after the preview, the holder is brought home."""
    driver = Driver.over(io)
    try:
        r = driver.strip_preview(out, after_pass)
    except Refused as e:
        return _refused(e)
    except Stopped as e:
        print(f"stopped in the preview: {e}", file=sys.stderr)
        print(_status_trail(e.status), file=sys.stderr)
        return 5
    print("preview: %d lines in %.1f s, the motor stopped %.2f s after the last data, reg 0x101 = %02x; the holder stays at the far end"
          % (r["lines"], r["passes"][0]["pass_seconds"], r["passes"][0]["stop_seconds"], r["passes"][0]["status_after"]))
    code, passes = 0, []
    try:
        code = run_meter(out / "pass.raw", out)
        if code == 0 and not preview_only:
            found = []
            for n, f in enumerate(json.loads((out / "prescan.json").read_text())["frames"], 1):
                p = f["pass"]
                if only is None or n in only:
                    found.append({"first_line": p["first_line"], "lines": p["lines"], "number": n,
                                  "sweep": p["sweep"][:1] if single else p["sweep"],
                                  **({"pixels": p["pixels"]} if "pixels" in p else {})})
            if not found:
                print("none of the frames asked for is in the preview", file=sys.stderr)
                code = 6
            else:
                passes = framescan.from_far_end(found, r["position"])
    except Exception as e:  # the holder must not be left at the far end
        print(f"after the preview: {e}", file=sys.stderr)
        code = code or 6
    if not passes:
        try:
            h = driver.strip_home()
            print("the holder is home (a short pass backward, %.1f s back)" % h["passes"][0]["return_seconds"])
        except (Refused, Stopped) as e:
            print(f"the holder is NOT home: {e}; switch the scanner off and on, then eject", file=sys.stderr)
            return 5
        return code
    print("%d passes, %.1f minutes of passes; no move before them" % (len(passes), framescan.sweep_seconds(passes) / 60))
    for n, p in enumerate(passes, 1):
        print("  pass %d: %s, exposure %g, lines %d to %d, %s%s" % (
            n, "crossing at 300 dpi to frame %d" % p["frame"] if p.get("crossing") else "frame %d" % p["frame"], p["exposure"],
            p["at_line"], p["at_line"] + p["lines"] * 3600 // p.get("dpi", 3600), "backward" if p.get("reverse") else "forward",
            "" if p.get("here") else ", after the way home and a move"))
    try:
        s = driver.strip_frames(out, passes, average=True)
    except Refused as e:
        print(f"nothing sent: {e}", file=sys.stderr)
        try:
            driver.strip_home()
        except (Refused, Stopped) as e2:
            print(f"the holder is NOT home: {e2}; switch the scanner off and on, then eject", file=sys.stderr)
        return 7
    except Stopped as e:
        print(f"stopped: {e}", file=sys.stderr)
        print(_status_trail(e.status), file=sys.stderr)
        print("after:  " + _hx(e.after), file=sys.stderr)
        return 5
    for n, (p, d) in enumerate(zip(passes, s["passes"]), 1):
        print("  pass %d: %.1f s, %s" % (n, d["pass_seconds"], "stopped in %.2f s, reg 0x101 = %02x" % (d["stop_seconds"], d["status_after"])
                                        if "stop_seconds" in d else "home in %.1f s" % d["return_seconds"]))
    print("after:  " + _hx(s["after"]))
    print(f"{out}: frame-N.raw per pass and passes.json; next: python3 tools/merge.py {out}")
    return 0 if keep else run_quit(io)


def run_scan(io: UsbIo, out: Path, step_select: int = scan.DEFAULT_STEPS, levels=scan.FLAT, exposure: int = scan.EXPOSURE,
             dpi: int = 3600, after_pass: bool = False, mirror: bool = False, strip: bool = False,
             sensor_speed: int = 2, motor_current: int | None = None, average: bool = False) -> int:
    seen = [0]

    def report(e: dict) -> None:
        if e["event"] == "data":
            got, total = e["got"], e["total"]
            before, seen[0] = seen[0], got
            if got * 20 // total != before * 20 // total:
                print(f"pass: {got * 100 // total} %", flush=True)

    try:
        r = Driver.over(io, report=report).scan(out, ScanOptions(step_select, levels, exposure, dpi, after_pass, sensor_speed, motor_current))
    except Refused as e:
        return _refused(e)
    except Stopped as e:
        print(f"stopped: {e}", file=sys.stderr)
        print(_status_trail(e.status), file=sys.stderr)
        print("after:  " + _hx(e.after))
        print(f"{e.raw}: {e.lines} lines of {e.of_lines}")
        print("switch the scanner off and on before the next try", file=sys.stderr)
        return 5
    print("after:  " + _hx(r["after"]))
    print(f"{r['raw']}: {r['lines']} lines of {r['of_lines']}")
    print("gain codes %s, offsets %s for the dark lines and %s for the pass" % (r["gains"], r["dark_offsets"], r["scan_offsets"]))
    if sensor_speed == 1:
        _still_report(r)
    else:
        _dark_report(r)
    print("pass %.1f s, holder back %.1f s after the last data" % (r["pass_seconds"], r["return_seconds"]))
    raw = r["raw"]
    if sensor_speed == 1:
        from .picture import wide  # numpy is not needed for the rest of the driver

        raw = wide.develop(out, average=average)
        if average:
            (out / "sensor.raw").unlink()
    return run_frames(raw, out, dpi=dpi, mirror=mirror, strip=strip)


def _still_report(r: dict) -> None:
    """How long each block of still lines of a pass at sensor speed 1 took."""
    for name, seconds in r["still_seconds"].items():
        print("still lines, %s: scan %.2f s" % ("white" if name == "white" else "dark at exposure %s" % name, seconds))


def _dark_report(r: dict) -> None:
    """What the dark lines at the line periods of the passes read above the
    vendor's, per channel, and how long each of those scans took."""
    mean = lambda level: [sum(level[c::3]) / len(level[c::3]) for c in range(3)]
    base = mean(r["dark"])
    for n, seconds in r["dark_seconds"].items():
        rise = ", ".join("%+.1f" % (a - b) for a, b in zip(mean(r["dark_by_exposure"][n]), base))
        print("dark lines at exposure %g: %s counts against exposure 1 (red, green, blue), scan %.2f s (%.2f if the line period held)"
              % (n, rise, seconds, 0.7168 * n))


def run_quit(io: UsbIo) -> int:
    try:
        r = Driver.over(io).quit()
    except Refused as e:
        return _refused(e)
    except Stopped as e:
        print(f"stopped: {e}", file=sys.stderr)
        print(_status_trail(e.status), file=sys.stderr)
        print("after:  " + _hx(e.after), file=sys.stderr)
        return 5
    print("move %.3f s (vendor %.2f)" % (r["move_seconds"], quit.MOVE_SECONDS))
    print(_status_trail(r["status"]))
    print("after:  " + _hx(r["after"]))
    print("switch the scanner off and on before the next start")
    return 0


def run_movetest(io: UsbIo, percent: int) -> int:
    """The speed trial of optiscan/movetest.py; not a vendor sequence."""
    rq = start.BREQUEST
    read_state = lambda: tuple(io.read_reg(reg, rq) for reg in calibrate.AFTER_LOAD_REGS)
    reason = steptest.after_load_problem(read_state(), io.read_reg(0x03, rq), io.read_reg(0x101, rq))
    if reason is None and io.read_reg(0xA0, rq) not in (0x09, moves.reg_a0()):
        reason = "reg 0x0a0 is not 09"
    if reason:
        print(f"nothing sent: {reason}", file=sys.stderr)
        return 7
    io.join()
    try:
        run = movetest.MoveTest(io, percent)
    except ValueError as e:
        print(f"nothing sent: {e}", file=sys.stderr)
        return 7
    try:
        r = run.run()
    except Aborted as e:
        print(f"stopped: {e}", file=sys.stderr)
        print(_status_trail(run.status), file=sys.stderr)
        print("switch the scanner off and on before the next try", file=sys.stderr)
        return 5
    print("%d %% of the curve (the vendor's moves: %d): forward %.3f s (planned %.3f), back %.3f s, sensor back after %.3f s"
          % (percent, movetest.VENDOR_PERCENT, r["forward_seconds"], r["planned_seconds"], r["back_seconds"], r["sensor_back_seconds"]))
    print("the sensor back sooner than at %d %% means steps lost on the way forward" % movetest.VENDOR_PERCENT)
    print(_status_trail(r["status"]))
    return 0


def run_steptest(io: UsbIo, step_select: int, current: int | None = None) -> int:
    """The trial move of optiscan/steptest.py; not a vendor sequence."""
    rq = start.BREQUEST
    read_state = lambda: tuple(io.read_reg(reg, rq) for reg in calibrate.AFTER_LOAD_REGS)
    reason = steptest.after_load_problem(read_state(), io.read_reg(0x03, rq), io.read_reg(0x101, rq))
    if reason is None and io.read_reg(0xA0, rq) not in (steptest.REG_A0[steptest.HALF], moves.reg_a0()):
        reason = "reg 0x0a0 is not 09"
    if reason:
        print(f"nothing sent: {reason}", file=sys.stderr)
        return 7
    io.join()
    run = steptest.StepTest(io, step_select, current=current)
    after = lambda: _hx({**dict(zip(calibrate.AFTER_LOAD_REGS, read_state())), 0xA0: io.read_reg(0xA0, rq), 0x101: io.read_reg(0x101, rq)})
    try:
        r = run.run()
    except Aborted as e:
        print(f"stopped: {e}", file=sys.stderr)
        print(_status_trail(run.status), file=sys.stderr)
        print("after:  " + after(), file=sys.stderr)
        print("switch the scanner off and on before the next try", file=sys.stderr)
        return 5
    print(
        "forward %.3f s (planned %.2f), back %.3f s, sensor back after %.3f s"
        % (r["forward_seconds"], steptest.MOVE_SECONDS, r["back_seconds"], r["sensor_back_seconds"])
    )
    print(_status_trail(r["status"]))
    print("after:  " + after())
    return 0


def run_scan_and_eject(io: UsbIo, out: Path, step_select: int = scan.DEFAULT_STEPS, levels=scan.FLAT,
                       exposure: int = scan.EXPOSURE, dpi: int = 3600, after_pass: bool = False,
                       mirror: bool = False, strip: bool = False, sensor_speed: int = 2,
                       motor_current: int | None = None, average: bool = False) -> int:
    """The scan, then the quit move that brings the holder out. After a scan
    that did not end well nothing more is sent."""
    more = {key: True for key, on in (("after_pass", after_pass), ("mirror", mirror), ("strip", strip)) if on}
    if sensor_speed != 2:
        more["sensor_speed"] = sensor_speed
    if motor_current is not None:
        more["motor_current"] = motor_current
    if sensor_speed != 2:
        more["average"] = average
    return run_scan(io, out, step_select, levels, exposure, dpi, **more) or run_quit(io)


def run_session(io: UsbIo, out: Path, wait_seconds: float, steps=None, step_select: int = scan.DEFAULT_STEPS,
                levels=scan.FLAT, exposure: int = scan.EXPOSURE, dpi: int = 3600, mirror: bool = False,
                sensor_speed: int = 2, average: bool = False) -> int:
    """start, load, scan and quit one after the other; the first step that
    does not end well ends the session. Each step checks the scanner's state
    itself before it sends anything."""
    steps = steps or (
        ("start", lambda: run_start(io)),
        ("load", lambda: run_load(io, wait_seconds)),
        ("scan", lambda: run_scan(io, out, step_select, levels, exposure, dpi, **({"mirror": True} if mirror else {}),
                                  **({"sensor_speed": 1, "average": average} if sensor_speed == 1 else {}))),
        ("quit", lambda: run_quit(io)),
    )
    for name, step in steps:
        print(f"--- {name}", flush=True)
        code = step()
        if code:
            print(f"session ended at {name}", file=sys.stderr)
            return code
    return 0


# Commands that write nothing or begin with the start-up registers, which set
# reg 0xa0 = 09 themselves.
COLD_COMMANDS = ("status", "init", "start", "eject", "session")


def half_step_moves_problem(reg_a0: int) -> str | None:
    """Reason not to make fast moves in the vendor's half steps, or None.
    With `--half-step-moves` nothing writes reg 0xa0 before a move, as in the
    recordings; if an earlier command left the step select of fast moves at
    another value, the half-step table and its ramp of 255 steps would run in
    those steps: four times the acceleration with eighth steps."""
    fast = reg_a0 >> 3 & 7
    if fast == moves.HALF:
        return None
    return ("reg 0x0a0 reads %02x: an earlier command left the fast moves in other than half steps "
            "(step select %d); run this command without --half-step-moves, or switch the scanner "
            "off and on and use --half-step-moves from the start" % (reg_a0, fast))


SPEED_HELP = ("sensor speed of the pass. Default 1: both rows of the sensor are read (10368 pixels a line, no chip shading table; "
              "picture/wide.py does the flat field and brings the rows together) and averaged into lines of 5184 pixels. "
              "A whole pass and a scan frame by frame with a return after every frame ran on the scanner at speed 1 (2026-12-08); "
              "not run: the averaged output itself, chains of frames in one run, exposure 1, a cancel and 7200 dpi at speed 1, "
              "--per-channel and --ultra at speed 1. 2 is the vendor's one row of 5184 pixels, for comparison; it is also "
              "taken by itself, with one line saying why, for --dpi below 3600, --vendor-levels and --open-light (those need "
              "the chip's shading table and levels), and by default for a whole pass with --after-pass (not run at speed 1). "
              "Prescan is always at speed 2")
ULTRA_RES_HELP = ("keep both rows: lines of 10368 pixels instead of the average (sensor speed 1; whole pass and scan frame by frame; "
                  "does not go with --dpi below 3600, --vendor-levels, --open-light, --per-channel, --ultra, --sensor-speed 2; "
                  "same state of testing as --sensor-speed 1)")
WHOLE_AFTER_PASS = "a whole pass with --after-pass has not been run at sensor speed 1 (use --plan, or --sensor-speed 2)"


def choose_speed(args, parser) -> None:
    """Sets args.sensor_speed (1 or 2) and args.average of `scan` and `session`:
    speed 1 averaged unless asked otherwise, speed 2 (one line printed) where
    speed 1 cannot run; a request that cannot be met is an error."""
    ultra_res = args.ultra_resolution
    wanted = args.sensor_speed
    plan = getattr(args, "plan", None)
    must = []  # speed 1 cannot run: it needs the chip's levels or shading table
    if args.dpi < 3600:
        must.append("--dpi below 3600")
    if args.vendor_levels:
        must.append("--vendor-levels")
    if getattr(args, "open_light", False):
        must.append("--open-light")
    after = [] if plan or not getattr(args, "after_pass", False) else ["--after-pass without --plan"]
    if ultra_res and wanted == 2:
        parser.error("--ultra-resolution is two rows of the sensor: it does not go with --sensor-speed 2")
    if (wanted == 1 or ultra_res) and (must or after):
        if after and not must:
            parser.error(WHOLE_AFTER_PASS)
        parser.error("sensor speed 1 does not go with %s (they need the chip's levels at speed 2)" % ", ".join(must))
    if ultra_res and (getattr(args, "per_channel", False) or getattr(args, "ultra", False)):
        parser.error("--ultra-resolution does not go with --per-channel or --ultra (merge.py needs lines of 5184 pixels)")
    if wanted == 2 or must or after:
        if wanted != 2:
            print("sensor speed 2 (the vendor's one row), because of %s" % ", ".join(must + after))
        args.sensor_speed = 2
    else:
        args.sensor_speed = 1
    args.average = args.sensor_speed == 1 and not ultra_res


def run_detect(look=detect.on_usb) -> int:
    """`optiscan detect`: the Plustek scanners on USB, one to a line, the one Connect goes to first."""
    try:
        found = look()
    except LibusbNotFound as e:
        print(e, file=sys.stderr)
        return 2
    for f in found:
        print(detect.describe(f))
    if not found:
        print(f"no Plustek scanner on USB ({models.VENDOR_ID:04x}): switched off, asleep or unplugged")
    return 0 if detect.choose(found) else 3


def run_8300i(args, make_driver=None, ask=input) -> int:
    """`optiscan 8300i status|scan` (optiscan/of8300i.py): pyopticfilm opens the scanner and warms it up, then the status,
    or frames scanned where the holder stands and added to a strip folder; the lamp off and the scanner let go at the
    end, also after an error or Ctrl-C. `make_driver` and `ask` are for the tests."""
    driver = (make_driver or (lambda: of8300i.Driver()))()
    try:
        status = driver.connect()
    except (of8300i.Missing, of8300i.OtherApp, ScannerNotFound, LibusbNotFound) as e:
        print(e, file=sys.stderr)
        return 2
    except Exception as e:  # pyopticfilm's own errors, in its words
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        driver.close()
        return 4
    try:
        if args.cmd8 == "status":
            if args.json:
                print(json.dumps(status, indent=1))
            else:
                d = status["decoded"]
                print(f"{status['usb']['model']} ({status['usb']['id']}), {status['usb']['driver']}: carriage "
                      f"{'home' if d['at_home'] else 'away from home'}, lamp {'on' if d['lamp_on'] else 'off'}")
            return 0
        o = of8300i.Options(args.dpi, args.exposure, args.passes, args.infrared)
        out = args.out or of8300i.new_folder(Path("local/scans"))
        have = of8300i.side(out)
        if have.get("frames") and have.get("dpi") != o.dpi:
            print(f"{out} is a strip at {have.get('dpi')} dpi: give another --out for {o.dpi} dpi", file=sys.stderr)
            return 6
        for i in range(args.frames):
            if i:
                ask("Push the holder to the next frame, then press Enter (Ctrl-C stops). ")
            number = of8300i.count(out) + 1
            print(f"frame {number}: {of8300i.describe(o)}", flush=True)
            shown = [-1]

            def progress(share: float) -> None:
                step = int(share * 20)
                if step > shown[0]:
                    shown[0] = step
                    print(f"\r  {step * 5:3d} %", end="", flush=True)

            image = driver.scan(o, progress)
            print()
            added = of8300i.add_frame(out, image, o, scanner=driver.model)
            if args.tiff:
                rgb = image.rgb
                path = out / f"frame-{added['number']}.tif"
                tiff.write(path, rgb.shape[1], rgb.shape[0], (row.astype("<u2").tobytes() for row in rgb), o.dpi)
                print(f"  {path}: {rgb.shape[1]} x {rgb.shape[0]}, linear, as pyopticfilm gave it")
            print(f"  {out}: frame {added['number']}, lines {added['window'][0]}-{added['window'][1]} of pass.raw", flush=True)
        print(f"open it in the editor: python app/server.py {out}")
        return 0
    except KeyboardInterrupt:
        driver.cancel()
        print("\ninterrupted: the lamp goes off and the scanner is let go; `optiscan 8300i status` brings the carriage home",
              file=sys.stderr)
        return 130
    except Exception as e:
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 4
    finally:
        driver.close()


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(argv)
    except KeyboardInterrupt:
        # nothing is sent from here: a sequence may have stopped half way, and a write now could make it worse
        print("interrupted: the scanner may still be moving; switch it off, wait 30 s, then run status", file=sys.stderr)
        return 130
    finally:
        moves.select = moves.HALF  # the module's own value, for whoever imported it
        moves.percent = moves.VENDOR_PERCENT


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="optiscan")
    parser.add_argument("--version", action="version", version="optiscan " + __version__)
    parser.add_argument(
        "--half-step-moves", action="store_true",
        help="fast holder moves (start, load, quit, to a frame, the return after a pass) in the vendor's half steps; default: eighth steps, not the vendor's, a quieter motor. Goes before the command",
    )
    parser.add_argument(
        "--vendor-speed-moves", action="store_true",
        help="fast holder moves at the vendor's top speed, 80 %% of the motor curve; default: 100 %% (the motor kept its steps up to 120 %% in the trial of 2026-12-10). Goes before the command",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("status", help="read scanner state (read-only)")
    st.add_argument("--json", action="store_true")
    st.add_argument(
        "--brequest",
        type=lambda s: int(s, 0),
        default=0x04,
        help="bRequest for register reads (0x04 Windows driver, 0xA0 macOS driver)",
    )
    sub.add_parser("init", help="write the start-up registers (no motion)")
    sub.add_parser("start", help="the vendor's cold start (moves the holder if one is in)")
    sub.add_parser(
        "eject",
        help="bring a holder out: the cold start, whose move runs an inch outwards from any depth. "
        "For a scanner just switched off and on; if the holder is still inside, off, on and once more",
    )
    ld = sub.add_parser("load", help="the vendor's holder load, after start (two moves)")
    ld.add_argument("--wait", type=float, default=60.0, help="seconds to wait for the holder")
    cal = sub.add_parser("calibrate", help="the vendor's front-end calibration, after load (no motion)")
    cal.add_argument("--sensor-speed", type=int, choices=(1, 2), default=2, help="1: a trial with the config's register set for sensor speed 1 and a white line of twice the pixels, to see whether the sensor gives 7200 per inch across (never sent by the vendor, run on the scanner once; 2 is the vendor's)")
    cal.add_argument("--channel-exposure", type=_percents, metavar="R,G,B", help="a trial: one more white line with the chip's exposure per colour switched on (TGMODE 1, EXPR/EXPG/EXPB), per cent for red, green, blue, e.g. 100,50,100; tells whether the sensor has a shutter per colour (never sent by the vendor, run on the scanner twice)")
    cal.add_argument("--no-holder", action="store_true", help="a trial, not the vendor's: after start with the slot empty, no load; the load's last register writes (no motor) are sent in its place")
    sc = sub.add_parser("scan", help="the vendor's whole scan, after load (moves the holder through and back), then the holder comes out")
    sc.add_argument("--out", type=Path, help="directory for pass.raw and the pictures (default local/scans/<time>)")
    sc.add_argument("--half-steps", action="store_true", help="the pass in half steps as the vendor makes it (default: eighth steps, a quieter motor)")
    sc.add_argument("--quarter-steps", action="store_true", help="the whole pass in quarter steps, the default before 2026-12-08 (the passes of --plan are always made in eighth steps)")
    sc.add_argument("--motor-current", type=int, choices=(0, 1, 2, 3), help="a trial, not run in a pass (in short moves the current made no audible difference): the motor's reference voltage during the pass (reg 0x3b bits 6-7; the vendor's is 3, which end is less current is not known); a whole pass only")
    sc.add_argument("--keep", action="store_true", help="leave the holder inside: do not send the quit move after the scan")
    sc.add_argument("--vendor-levels", action="store_true", help="calibration levels as the vendor has them (default: white lines kept below full scale, so that the scanner evens out the light across the film)")
    sc.add_argument("--exposure", type=_exposure, help="exposure of a line in the pass, in units of the vendor's, 1 to 8, also in between as 2.5 (a number in between has not been run on the scanner) (default 2: less noise in dense film, a pass of 7 minutes; 1 is the vendor's, 3.5 minutes; above 1 for negatives only)")
    sc.add_argument("--dpi", type=int, choices=session.PASS_DPIS, default=3600, help="lines per inch along the holder (default 3600). Below it the pass is made in half steps, faster: 300 dpi is a pass of 17 s at exposure 1. 7200: twice the lines, twice the time, the pictures average two lines. Not a setting seen in a recording of the vendor's program")
    sc.add_argument("--sensor-speed", type=int, choices=(1, 2), default=None, help=SPEED_HELP)
    sc.add_argument("--ultra-resolution", action="store_true", help=ULTRA_RES_HELP)
    sc.add_argument("--open-light", action="store_true", help="for a pass over an empty holder: open light brought to 3/4 of full scale instead of above it (not a vendor setting)")
    sc.add_argument("--mirror", action="store_true", help="mirror the pictures across the film, for a film that lies in the holder the other side up (the .raw files stay as scanned)")
    sc.add_argument("--strip", action="store_true", help="write the whole pass as one picture, strip.tif, instead of cutting the frames; python3 tools/cut.py cuts and turns them afterwards (not with --plan)")
    sc.add_argument("--after-pass", action="store_true", help="start from the state a pass leaves with the holder inside (after prescan or scan --keep) instead of after load. Not seen in a recording; run on the scanner once, with --plan, and not without it")
    sc.add_argument("--plan", type=Path, help="scan frame by frame, each frame with the exposure a prescan gave it: prescan.json or its directory (optiscan/framescan.py; not the vendor's sequence, run on the scanner once)")
    sc.add_argument("--exposures", type=_exposures, help="with --plan: the exposure of each frame instead of the plan's, as 3,3,6,3,3,8")
    sc.add_argument("--per-channel", action="store_true", help="with --plan: scan every frame by there-and-back passes, one per exposure of its sweep from `meter`, one calibration, the holder home after each frame; merge them with tools/merge.py (not the vendor's sequence, run on the scanner once, on one frame)")
    sc.add_argument("--ultra", action="store_true", help="with --plan: every frame twice, both passes forward: the ordinary pass, then one at the exposure blue can take (from `meter`; --channel-exposures R,G,B by hand); tools/merge.py joins them, which lowers the scanner's noise in blue and in the dense places of green (not the vendor's sequence)")
    sc.add_argument("--repeat", type=int, default=0, metavar="N", help="with --ultra: N forward passes (2 to 8) at the frame's ordinary exposure instead of the pair, so that all three colours gain")
    sc.add_argument("--frames", type=_numbers, metavar="N,N,...", help="with --per-channel or --ultra: scan only these frames of the plan, numbered from 1")
    sc.add_argument("--channel-exposures", metavar="R,G,B", help="with --per-channel: sweep every frame with the distinct values of these three exposures instead of the plan's, each one of %s" % (framescan.ChannelPasses.exposures,))
    pre = sub.add_parser("prescan", help="a quick pass at 300 dpi (17 s and the way back), holder left inside, then the longest exposure the film can take")
    pre.add_argument("--out", type=Path, help="directory for pass.raw, the pictures and prescan.json (default local/scans/<time>-prescan)")
    pre.add_argument("--after-pass", action="store_true", help="start from the state a pass leaves instead of after load (not yet run on the scanner)")
    ow = sub.add_parser("oneway", help="a strip with no idle move: preview forward, the holder stays at the far end, the frames from there backward, further exposures forward and backward, home once (not run on the scanner)")
    ow.add_argument("--out", type=Path, help="directory for the preview, the frames and passes.json (default local/scans/<time>-oneway)")
    ow.add_argument("--after-pass", action="store_true", help="start from the state a pass leaves with the holder inside")
    ow.add_argument("--frames", type=_numbers, metavar="N,N,...", help="scan only these frames, numbered from 1 as the preview finds them")
    ow.add_argument("--single", action="store_true", help="one pass per frame: no further exposures")
    ow.add_argument("--preview-only", action="store_true", help="the preview, then the holder home from the far end: the first trial")
    ow.add_argument("--keep", action="store_true", help="leave the holder inside after the scan")
    mt = sub.add_parser("meter", help="measure the frames of a stored pass as prescan does (no scanner needed)")
    mt.add_argument("raw", type=Path, help="pass.raw of a scan made with the default levels")
    mt.add_argument("--out", type=Path, help="directory for prescan.json and, for a pass of 600 dpi or less, preview.png")
    se = sub.add_parser("session", help="start, load, scan and quit in one go (scanner just switched on)")
    se.add_argument("--wait", type=float, default=120.0, help="seconds to wait for the holder")
    se.add_argument("--out", type=Path, help="directory for pass.raw and the pictures (default local/scans/<time>)")
    se.add_argument("--half-steps", action="store_true", help="the pass in half steps as the vendor makes it (default: eighth steps, a quieter motor)")
    se.add_argument("--vendor-levels", action="store_true", help="calibration levels as the vendor has them")
    se.add_argument("--exposure", type=_exposure, help="exposure of a line in the pass, in units of the vendor's, 1 to 8, also in between as 2.5 (a number in between has not been run on the scanner) (default 2: less noise in dense film, a pass of 7 minutes; 1 is the vendor's, 3.5 minutes; above 1 for negatives only)")
    se.add_argument("--mirror", action="store_true", help="mirror the pictures across the film, for a film that lies in the holder the other side up (the .raw files stay as scanned)")
    se.add_argument("--dpi", type=int, choices=session.PASS_DPIS, default=3600, help="resolution of the pictures (default 3600); below it the pass is made in half steps, faster")
    se.add_argument("--ultra-resolution", action="store_true", help=ULTRA_RES_HELP)
    sub.add_parser("quit", help="the vendor's quit after a scan (one holder move, standby)")
    stp = sub.add_parser("steptest", help="trial, not a vendor move: 6 mm at the speed of the pass and back, after load")
    stp.add_argument("steps", choices=("full", "half", "quarter", "eighth", "code4"), help="full is step select 0, never written by the vendor and not run; eighth is the finest the scanner does; code4 is step select 4, which only made the motor hum (2026-12-08)")
    stp.add_argument("--current", type=int, choices=(0, 1, 2, 3), help="reference voltage of the forward move (reg 0x3b bits 2-3; the vendor's is 3, which end is less current is not known; not run)")
    mv = sub.add_parser("movetest", help="trial, not a vendor move (run on the scanner 2026-12-10): the load's forward move at another top speed and back, after load")
    mv.add_argument("--speed", type=int, default=movetest.VENDOR_PERCENT, metavar="PERCENT", help="top speed in per cent of the motor curve, 50 to 250 (default 80, the vendor's: the figure to compare with)")
    sw = sub.add_parser("sweep", help="trial, not a vendor sequence, run on the scanner once: open light at several gain codes and line periods, 128 lines dark and 128 lit each, after load (no motion, no film needed)")
    sw.add_argument("--gains", type=_triple, action="append", metavar="R,G,B", help="gain codes of a round, 0 to 63; may be given several times (default 0,0,0 and 27,12,22)")
    sw.add_argument("--periods", type=_numbers, default=sweep.PERIODS, help="line periods in per cent of the vendor's (default 100,125,150,175,200,250)")
    sw.add_argument("--out", type=Path, help="directory for the blocks (default local/captures/sweep-<time>)")
    sw.add_argument("--no-holder", action="store_true", help="a trial, not the vendor's: after start with the slot empty, no load; the load's last register writes (no motor) are sent in its place")
    ft = sub.add_parser("frametest", help="trial, not a vendor sequence, run on the scanner once: the start of the first frame scanned several times with different exposures at fixed gain codes, after load (moves the holder), then the holder comes out")
    ft.add_argument("--exposures", type=_exposures, default=frametest.DEFAULT, help="exposure of each pass in units of the vendor's, from %s; the same twice gives the noise (default %s)" % (frametest.EXPOSURES, ",".join(map(str, frametest.DEFAULT))))
    ft.add_argument("--gains", type=_triple, default=frametest.UNIT_GAIN, metavar="R,G,B", help="gain codes, 0 to 63 (default 0,0,0: unit gain)")
    ft.add_argument("--first-line", type=int, default=frametest.FIRST_LINE, help="first line of the passes, counted in a whole pass at 3600 dpi (default %d)" % frametest.FIRST_LINE)
    ft.add_argument("--lines", type=int, default=frametest.LINES, help="lines of each pass (default %d; a whole frame is 5549)" % frametest.LINES)
    ft.add_argument("--keep", action="store_true", help="leave the holder inside: do not send the quit move")
    ft.add_argument("--after-pass", action="store_true", help="start from the state a pass leaves instead of after load (run on the scanner 2026-12-09)")
    ft.add_argument("--out", type=Path, help="directory for the passes (default local/scans/<time>-frametest)")
    st = sub.add_parser("speedtest", help="trial, not a vendor sequence, run on the scanner once: the same lines read at sensor speed 1 (10368 pixels across) and at speed 2, after load (moves the holder), a blade or film in the holder, then the holder comes out")
    st.add_argument("--first-line", type=int, default=speedtest.FIRST_LINE, help="first line of the passes, counted in a whole pass at 3600 dpi (default %d)" % speedtest.FIRST_LINE)
    st.add_argument("--lines", type=int, default=speedtest.LINES, help="lines of each pass (default %d)" % speedtest.LINES)
    st.add_argument("--keep", action="store_true", help="leave the holder inside: do not send the quit move")
    st.add_argument("--out", type=Path, help="directory for the passes (default local/scans/<time>-speedtest)")
    bt = sub.add_parser("backtest", help="trial, not a vendor sequence, run once: the start of the first frame scanned forwards, then backwards (reg 0x02 = 34), after load (moves the holder), then the holder comes out")
    bt.add_argument("--first-line", type=int, default=backtest.FIRST_LINE, help="first line of the forward pass, counted in a whole pass at 3600 dpi (default %d)" % backtest.FIRST_LINE)
    bt.add_argument("--lines", type=int, default=backtest.LINES, help="lines of each pass (default %d; first line + 2 x lines must stay within a whole pass)" % backtest.LINES)
    bt.add_argument("--exposure", type=int, default=backtest.EXPOSURE, help="exposure of both passes in units of the vendor's (default %d)" % backtest.EXPOSURE)
    bt.add_argument("--sweeps", type=_numbers, metavar="E1,E2,...", help="instead: one pass per exposure over the same lines, forward and backward in turn, without the return and the fast move in between (at least two, each one of %s; run once on the scanner with 2,2,2,2)" % (framescan.FramePasses.exposures,))
    bt.add_argument("--pause", type=float, default=0.0, metavar="SECONDS", help="with --sweeps: wait this long with the motor stopped before each pass that starts where the last one stopped (run on the scanner once)")
    bt.add_argument("--keep", action="store_true", help="leave the holder inside: do not send the quit move")
    bt.add_argument("--after-pass", action="store_true", help="start from the state a pass leaves instead of after load (not yet run on the scanner)")
    bt.add_argument("--out", type=Path, help="directory for the passes (default local/scans/<time>-backtest)")
    sub.add_parser("detect", help="which Plustek scanners are on USB and what OptiScan does with each: only the ids on the bus are read, no scanner is opened")
    e8 = sub.add_parser("8300i", help="the OpticFilm 8300i (07b3:181f), scanned through pyopticfilm (pip install pyopticfilm libusb-package); nothing of the 135's sequences is sent to it")
    e8sub = e8.add_subparsers(dest="cmd8", required=True)
    e8st = e8sub.add_parser("status", help="open the 8300i, warm it up (pyopticfilm: the carriage home, the lamp on), print its state, let it go")
    e8st.add_argument("--json", action="store_true")
    e8sc = e8sub.add_parser("scan", help="scan the frame where the holder stands into a strip folder that the editor opens (app/server.py <folder>); with --frames N, N frames one after another, the holder pushed on by hand between them")
    e8sc.add_argument("--out", type=Path, help="the strip folder (default local/scans/<time>-8300i); a strip of the 8300i there at the same resolution is added to")
    e8sc.add_argument("--dpi", type=int, choices=of8300i.DPIS, default=3600, help="resolution (default 3600)")
    e8sc.add_argument("--exposure", choices=of8300i.EXPOSURES, default="single",
                      help="single: one pass; adaptive: a short and a long pass merged, the long one metered on the frame; fixed: the long one 4x the short (as SilverFast)")
    e8sc.add_argument("--passes", type=int, choices=range(1, of8300i.MOST_PASSES + 1), default=1,
                      help="repeats of each pass, aligned and stacked by pyopticfilm for less noise (default 1)")
    e8sc.add_argument("--infrared", action="store_true", help="an infrared pass too, kept in infrared.raw for the dust")
    e8sc.add_argument("--frames", type=int, default=1, help="frames to scan; before each after the first the program waits for Enter")
    e8sc.add_argument("--tiff", action="store_true", help="each frame also as a linear 16-bit TIFF as pyopticfilm gives it (frame-N.tif)")
    fr = sub.add_parser("frames", help="cut the pictures out of a stored pass (no scanner needed)")
    fr.add_argument("raw", type=Path, help="pass.raw of a scan")
    fr.add_argument("--out", type=Path, help="directory for the pictures (default: next to the pass)")
    fr.add_argument("--mirror", action="store_true", help="mirror the pictures across the film, for a film that lies in the holder the other side up (the .raw files stay as scanned)")
    fr.add_argument("--strip", action="store_true", help="write the whole pass as one picture, strip.tif, instead of cutting the frames (tools/cut.py cuts it)")
    fr.add_argument("--offset", type=int, default=0, help="where the pass begins in the file, in bytes")
    fr.add_argument("--dpi", type=int, choices=session.PASS_DPIS, help="resolution of the pass along the holder (default: told from the number of lines)")
    args = parser.parse_args(argv)
    moves.select = moves.HALF if args.half_step_moves else moves.DEFAULT
    moves.percent = moves.VENDOR_PERCENT if args.half_step_moves or args.vendor_speed_moves else moves.FAST_PERCENT
    if args.cmd == "backtest" and args.pause and args.sweeps is None:
        parser.error("--pause goes with --sweeps")
    if args.cmd == "scan":
        if args.per_channel and not args.plan:
            parser.error("--per-channel goes with --plan")
        if args.ultra and not args.plan:
            parser.error("--ultra goes with --plan")
        if args.repeat and not args.ultra:
            parser.error("--repeat goes with --ultra")
        if args.repeat and not 2 <= args.repeat <= 8:
            parser.error("--repeat is 2 to 8")
        if args.ultra and args.per_channel:
            parser.error("--ultra and --per-channel are two ways to scan a frame: give one")
        if args.channel_exposures and not (args.per_channel or args.ultra):
            parser.error("--channel-exposures goes with --per-channel or --ultra")
        if args.frames and not (args.per_channel or args.ultra):
            parser.error("--frames goes with --per-channel or --ultra")
        if (args.per_channel or args.ultra) and args.exposures:
            parser.error("--exposures does not go with --per-channel or --ultra (use --channel-exposures)")
        if args.exposures and not args.plan:
            parser.error("--exposures goes with --plan")
        ignored = [name for name, on in (("--dpi", args.dpi != 3600), ("--exposure", args.exposure is not None),
                                         ("--half-steps", args.half_steps), ("--quarter-steps", args.quarter_steps),
                                         ("--vendor-levels", args.vendor_levels), ("--open-light", args.open_light)) if on]
        if args.plan and ignored:
            parser.error("with --plan the frames are scanned at 3600 dpi in eighth steps, with our levels and the plan's exposures: %s does not go with it" % ", ".join(ignored))
        if args.open_light and args.vendor_levels:
            parser.error("--open-light and --vendor-levels are two kinds of levels: give one")
        if args.channel_exposures:
            try:
                numbers = [int(e) for e in args.channel_exposures.split(",")]
            except ValueError:
                numbers = []
            if len(numbers) != 3 or any(n not in framescan.ChannelPasses.exposures for n in numbers):
                parser.error("--channel-exposures: three numbers, each one of %s" % (framescan.ChannelPasses.exposures,))
    if args.cmd in ("scan", "session"):
        other_levels = args.vendor_levels or getattr(args, "open_light", False)
        if other_levels and (args.exposure or 1) > 1:
            parser.error("--exposure above 1 goes with the default levels only")
        if args.exposure is None:
            args.exposure = 1 if other_levels else scan.EXPOSURE
        if not scan.exposure_allowed(args.exposure):
            parser.error("--exposure: a number from 1 to %d" % max(scan.EXPOSURES))
        if args.dpi > 3600 and args.half_steps:
            parser.error("--dpi 7200 is not made in half steps")

    if args.cmd == "scan" and args.half_steps and args.quarter_steps:
        parser.error("--half-steps or --quarter-steps, not both")
    if args.cmd == "scan" and args.motor_current is not None and (args.plan or args.dpi < 3600):
        parser.error("--motor-current is for a whole pass at 3600 or 7200 dpi")

    if args.cmd == "session":
        args.sensor_speed = None
    if args.cmd in ("scan", "session"):
        choose_speed(args, parser)

    mirror = getattr(args, "mirror", False)
    strip = getattr(args, "strip", False)
    if strip and getattr(args, "plan", None):
        parser.error("--strip is for a whole pass, not for a scan frame by frame (--plan)")
    if args.cmd == "frames":
        return run_frames(args.raw, args.out or args.raw.parent, args.offset, args.dpi, mirror, strip)
    if args.cmd == "meter":
        return run_meter(args.raw, args.out)
    if args.cmd == "detect":
        return run_detect()
    if args.cmd == "8300i":  # pyopticfilm's driver alone: nothing below (the 135's) runs for it
        if args.cmd8 == "scan" and args.frames < 1:
            parser.error("--frames: at least 1")
        return run_8300i(args)

    if _vendor_app_running():
        print("QuickScan Plus is running; quit it first.", file=sys.stderr)
        return 3
    try:
        io = UsbIo.open()
    except (ScannerNotFound, LibusbNotFound) as e:
        print(e, file=sys.stderr)
        return 2
    try:
        model = getattr(io, "model", models.OF135)
        if args.cmd != "status" and not model.writable:
            print(models.NOT_WRITABLE % model.name, file=sys.stderr)
            return 5
        if args.half_step_moves and args.cmd not in COLD_COMMANDS:
            reason = half_step_moves_problem(io.read_reg(0xA0, start.BREQUEST))
            if reason:
                print(f"nothing sent: {reason}", file=sys.stderr)
                return 7
        if args.cmd in ("start", "eject"):
            return run_start(io)
        if args.cmd == "load":
            return run_load(io, args.wait)
        if args.cmd == "calibrate":
            stamp = time.strftime("%Y%m%d-%H%M%S")
            name = f"calibrate-{stamp}" + ("-speed1" if args.sensor_speed == 1 else "") + ("-tg" if args.channel_exposure else "")
            if args.no_holder:
                name += "-noholder"
            return run_calibrate(io, Path("local/captures") / name, args.sensor_speed, args.channel_exposure, args.no_holder)
        if args.cmd == "scan":
            out = args.out or Path("local/scans") / time.strftime("%Y%m%d-%H%M%S")
            select = scan.HALF if args.half_steps or args.dpi < 3600 else scan.QUARTER if args.quarter_steps else scan.DEFAULT_STEPS
            levels = scan.OPEN_LIGHT if args.open_light else None if args.vendor_levels else scan.FLAT
            if args.per_channel or args.ultra:
                wanted = [int(e) for e in args.channel_exposures.split(",")] if args.channel_exposures else None
                try:
                    passes = plan_sweeps(args.plan, wanted, args.frames, args.ultra, args.repeat)
                except ValueError as e:
                    print(f"nothing sent: {e}", file=sys.stderr)
                    return 7
                return run_scan_per_channel(io, out, passes, args.after_pass, args.keep, mirror, args.sensor_speed, args.average)
            if args.plan:
                wanted = list(args.exposures) if args.exposures else None
                try:
                    passes = plan_passes(args.plan, wanted)
                except ValueError as e:
                    print(f"nothing sent: {e}", file=sys.stderr)
                    return 7
                more = {"sensor_speed": 1, "average": args.average} if args.sensor_speed == 1 else {}
                return (run_scan_frames if args.keep else run_scan_frames_and_eject)(io, out, passes, args.after_pass, mirror=mirror, **more)
            more = {key: True for key, on in (("after_pass", args.after_pass), ("mirror", mirror), ("strip", strip)) if on}
            if args.sensor_speed != 2:
                more["sensor_speed"] = args.sensor_speed
                more["average"] = args.average
            if args.motor_current is not None:
                more["motor_current"] = args.motor_current
            return (run_scan if args.keep else run_scan_and_eject)(io, out, select, levels, args.exposure, args.dpi, **more)
        if args.cmd == "sweep":
            out = args.out or Path("local/captures") / ("sweep-" + time.strftime("%Y%m%d-%H%M%S"))
            return run_sweep(io, out, args.gains or sweep.GAINS, args.periods, args.no_holder)
        if args.cmd == "frametest":
            out = args.out or Path("local/scans") / (time.strftime("%Y%m%d-%H%M%S") + "-frametest")
            code = run_frametest(io, out, args.exposures, args.first_line, args.lines, args.gains, args.after_pass)
            return code if code or args.keep else run_quit(io)
        if args.cmd == "speedtest":
            out = args.out or Path("local/scans") / (time.strftime("%Y%m%d-%H%M%S") + "-speedtest")
            code = run_speedtest(io, out, args.first_line, args.lines)
            return code if code or args.keep else run_quit(io)
        if args.cmd == "backtest":
            out = args.out or Path("local/scans") / (time.strftime("%Y%m%d-%H%M%S") + "-backtest")
            code = run_backtest(io, out, args.first_line, args.lines, args.exposure, args.after_pass,
                               *(() if args.sweeps is None else (args.sweeps,)),
                               **({"pause": args.pause} if args.pause else {}))
            return code if code or args.keep else run_quit(io)
        if args.cmd == "oneway":
            out = args.out or Path("local/scans") / (time.strftime("%Y%m%d-%H%M%S") + "-oneway")
            return run_oneway(io, out, args.frames, args.single, args.after_pass, args.keep, args.preview_only)
        if args.cmd == "prescan":
            out = args.out or Path("local/scans") / (time.strftime("%Y%m%d-%H%M%S") + "-prescan")
            return run_prescan(io, out, args.after_pass)
        if args.cmd == "session":
            out = args.out or Path("local/scans") / time.strftime("%Y%m%d-%H%M%S")
            return run_session(io, out, args.wait,
                               step_select=scan.HALF if args.half_steps or args.dpi < 3600 else scan.DEFAULT_STEPS,
                               levels=None if args.vendor_levels else scan.FLAT, exposure=args.exposure, dpi=args.dpi, mirror=mirror,
                               sensor_speed=args.sensor_speed, average=args.average)
        if args.cmd == "quit":
            return run_quit(io)
        if args.cmd == "movetest":
            return run_movetest(io, args.speed)
        if args.cmd == "steptest":
            select = {"full": steptest.FULL, "half": steptest.HALF, "quarter": steptest.QUARTER, "eighth": steptest.EIGHTH, "code4": steptest.CODE4}[args.steps]
            return run_steptest(io, select, *(() if args.current is None else (args.current,)))
        if args.cmd == "init":
            reason = why_not_writable(io.read_gpio(), io.read_reg(0x01), io.read_reg(0x101))
            if reason:
                print(f"nothing sent: {reason}", file=sys.stderr)
                return 7
            r = run_init(io)
            print(f"before: {_hx(r['before'])}")
            print(f"written and read back: {r['written']} registers, {len(r['differ'])} read back differently")
            for reg, want, got in r["differ"]:
                print(f"  reg {reg:03x}: wrote {want:02x}, reads {got:02x}")
            print("reg 0x101 over 2 s: " + " ".join(f"{v:02x}" for v in r["reg101_during_2s"]))
            print(f"after:  {_hx(r['after'])}")
            return 0
        report = collect(io, args.brequest)
    except ProtocolError as e:
        print(f"protocol error: {e}", file=sys.stderr)
        return 4
    except usb.core.USBError as e:
        print(f"usb error: {e}", file=sys.stderr)
        return 4
    finally:
        io.close()

    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"{report['usb']['model']}  {report['usb']['id']}  firmware {report['usb']['bcdDevice']}")
    if not io.model.writable:
        print("read only: " + models.NOT_WRITABLE % io.model.name)
    print(f"gpio  0x{report['gpio']:02x}")
    for name, value in report["regs"].items():
        print(f"reg {name} = 0x{value:02x}")
    for name, value in report["decoded"].items():
        print(f"{name}: {value}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
