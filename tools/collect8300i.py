"""Data from an OpticFilm 8300i for a driver of OptiScan's own: run by its owner, guided, with one archive to send back.

    .venv/bin/python tools/collect8300i.py                  the scanner on USB, about half an hour
    .venv/bin/python tools/collect8300i.py --full           also 1800, 2400 and 7200 dpi, and 7200 with infrared
    .venv/bin/python tools/collect8300i.py --only standing  part 5 alone: a few minutes, no film, the carriage stays home
    .venv/bin/python tools/collect8300i.py --capture FILE   a Wireshark recording of SilverFast, made ready to send
    .venv/bin/python tools/collect8300i.py --simulate --yes pyopticfilm's simulated scanner (pyopticfilm from GitHub)

What it does, each part recorded into files of its own:

    1. the state of the chip after power-on: registers are read, nothing is written
    2. the scanner warmed up by pyopticfilm
    3. the buttons on the scanner: which interrupt byte each one sends
    4. scans of one frame: 1200 dpi three times (does the carriage return to the same place?), with infrared, with the long
       exposure; 3600 dpi, also with infrared and the long exposure together; 3600 dpi with no film at all
    5. with the motor off, the carriage at home under the clear window, three steps: the lamp at five exposures and three
       gains, the dark, the infrared; the chip set up anew before each

Every command goes to the scanner through pyopticfilm, which is tried on this model. Nothing of OptiScan's own driver for the
135 is sent, the carriage makes pyopticfilm's ordinary scans and no other move, and the exposures of part 5 lie between
the two that SilverFast uses (15000 and 60000). After the first error of the scanner, or an unusual noise the person reports,
nothing more is scanned; pyopticfilm may still bring the carriage home.

A recording is what went over USB, in the format of tools/usbtrace/README.md: NAME.log with every command and reply, NAME.log.bulk
with the data of the sensor as the scanner sent it. tools/tracelog.py reads them.

The report is in two files: ...-report.zip, small, and ...-data.zip with the .bulk files, 1 to 2 GB. Nothing is sent
anywhere. What they hold and how to send them: docs/opticfilm-8300i-data.md.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import io
import json
import logging
import re
import signal
import struct
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import numpy as np  # noqa: E402

import live8300i as live  # noqa: E402
from live8300i import FAILED, LOOK, SKIPPED, Failed, ScannerError  # noqa: E402
from optiscan import detect, of8300i  # noqa: E402

FREE_GB, FREE_GB_FULL = 6, 20
STATUS_REGISTERS = (0x100, 0x101)  # read besides the registers pyopticfilm sets at the start
LADDER = (15000, 20000, 30000, 45000, 60000)  # line exposures in the chip's units: SilverFast's short and long one, and between
STRIP_DPI, STRIP_PIXELS, STRIP_LINES = 3600, 5184, 64
STRIP_WINDOW = {"strpixel": 242, "endpixel": 10610, "dpiset": 600}  # SilverFast's window of a full frame at 3600 dpi
LAMP_SETTLE = 1.0  # seconds after the lamp or the infrared is switched
CLIPPED = 65500


# ---- the recording ----

class Recorder:
    """Stands between pyopticfilm and the USB device and writes down every transfer, changing none. `begin` starts a new pair
    of files; until then nothing is recorded."""

    def __init__(self, inner, folder: Path):
        self.inner, self.folder = inner, folder
        self.log = self.bulk = None
        self.began = 0.0

    def begin(self, name: str) -> None:
        self.end()
        self.began = time.monotonic()
        path = self.folder / f"{name}.log"
        self.log, self.bulk = path.open("w"), Path(f"{path}.bulk").open("wb")

    def end(self) -> None:
        for f in (self.log, self.bulk):
            if f is not None:
                f.close()
        self.log = self.bulk = None

    def line(self, text: str) -> None:
        if self.log is not None:
            self.log.write(f"t={time.monotonic() - self.began:.6f} {text}\n")

    def note(self, text: str) -> None:
        self.line(f"NOTE {text}")

    def _data(self, way: str, pipe: int, data: bytes) -> None:
        if self.bulk is not None:
            self.line(f"BULK {way} pipe={pipe} len={len(data)} ret=0 off={self.bulk.tell()}")
            self.bulk.write(data)

    def control_msg(self, request_type, request, value, index, data_or_length, *, timeout_ms=None):
        reads = isinstance(data_or_length, int)
        sent = b"" if reads else bytes(data_or_length)
        head = (f"CTL {'IN' if reads else 'OUT'} rt={request_type:02x} rq={request:02x} val={value:04x} idx={index:04x} "
                f"len={data_or_length if reads else len(sent)}")
        try:
            reply = self.inner.control_msg(request_type, request, value, index, data_or_length, timeout_ms=timeout_ms)
        except BaseException as e:
            self.line(f"{head} ret=1 data={sent.hex()}")
            self.note(f"error {type(e).__name__}: {e}")
            raise
        self.line(f"{head} ret=0 data={(bytes(reply) if reads else sent).hex()}")
        return reply

    def bulk_read(self, size, *, timeout_ms=None):
        try:
            data = self.inner.bulk_read(size, timeout_ms=timeout_ms)
        except BaseException as e:
            self.line(f"BULK IN pipe=1 len={size} ret=1 off=-")
            self.note(f"error {type(e).__name__}: {e}")
            raise
        self._data("IN", 1, bytes(data))
        return data

    def bulk_write(self, data, *, timeout_ms=None):
        try:
            written = self.inner.bulk_write(data, timeout_ms=timeout_ms)
        except BaseException as e:
            self.line(f"BULK OUT pipe=2 len={len(data)} ret=1 off=-")
            self.note(f"error {type(e).__name__}: {e}")
            raise
        self._data("OUT", 2, bytes(data))
        return written

    def read_intr(self, timeout_ms=None):
        data = self.inner.read_intr(timeout_ms=timeout_ms)
        if len(data):
            self.note(f"interrupt {bytes(data).hex()}")
        return data

    def abort_bulk_in(self, *args, **kwargs):
        drained = self.inner.abort_bulk_in(*args, **kwargs)
        self.note(f"bulk in aborted, {drained} bytes drained")
        return drained

    def __getattr__(self, name):  # what pyopticfilm asks of the device besides the transfers
        return getattr(self.inner, name)


def firmware_of(serial) -> str:
    """The USB serial string of these scanners is a date that names the firmware, and the vendor's settings depend on it
    (docs/protocol.md). Anything that is not such a date could name the scanner itself and is not kept."""
    text = str(serial or "").strip()
    return text if re.fullmatch(r"20\d{6}", text) else f"not a date ({len(text)} characters, not kept)" if text else "none"


# ---- a recording of SilverFast made with Wireshark and USBPcap ----

def scanner_packets(source: Path, target: Path) -> dict:
    """The pcapng `source` copied to `target` without the devices that are not the scanner. USBPcap records every device of a hub
    unless told otherwise, so a keyboard's keys may be in it: only the devices that took a Genesys command (a vendor
    control transfer with request 04 or 0c) are kept, and of those no interrupt report longer than the scanner's one byte: a
    keyboard may have had the scanner's address before or after it."""
    def blocks(f):
        order = "<"
        while len(head := f.read(8)) == 8:
            if head[:4] == b"\x0a\x0d\x0d\x0a":
                magic = f.read(4)
                order = "<" if magic == b"\x4d\x3c\x2b\x1a" else ">"
                kind, size = struct.unpack(order + "II", head)
                head += magic
            else:
                kind, size = struct.unpack(order + "II", head)
            if size < 12 or size % 4:
                raise Failed(f"{source.name} is damaged or not a pcapng file")
            rest = f.read(size - len(head))
            if len(rest) < size - len(head):
                return  # the recording was cut off in its last packet
            yield order, kind, head + rest

    def packet(order, kind, block):
        """(device, whether this is a command of a Genesys scanner, whether it may be kept) of a USBPcap packet; None for
        another block."""
        if kind != 6:
            return None
        body = block[28:28 + struct.unpack(order + "I", block[20:24])[0]]
        if len(body) < 27:
            return None
        head = struct.unpack("<H", body[:2])[0]
        setup = body[head:head + 8]
        genesys = body[22] == 2 and head == 28 and body[27] == 0 and len(setup) == 8 and setup[0] in (0x40, 0xC0) and setup[1] in (0x04, 0x0C)
        return struct.unpack("<HH", body[17:21]), genesys, body[22] != 1 or len(body) - head <= 1

    with source.open("rb") as f:
        if f.read(4) != b"\x0a\x0d\x0d\x0a":
            raise Failed(f"{source.name} is not a pcapng file: in Wireshark, File > Save As, Wireshark/... - pcapng")
        f.seek(0)
        links, devices, scanners = set(), set(), set()
        for order, kind, block in blocks(f):
            if kind == 1:
                links.add(struct.unpack(order + "H", block[8:10])[0])
                continue
            found = packet(order, kind, block)
            if found:
                devices.add(found[0])
                if found[1]:
                    scanners.add(found[0])
        if links != {249}:
            raise Failed(f"{source.name} was not recorded with USBPcap (link types {sorted(links)})")
        if not scanners:
            raise Failed(f"there is no scanner in {source.name}: was the right USBPcap interface chosen?")
        kept = 0
        f.seek(0)
        with target.open("wb") as out:
            for order, kind, block in blocks(f):
                found = packet(order, kind, block)
                if kind in (1, 0x0A0D0D0A) or (found and found[0] in scanners and found[2]):  # sections, interfaces and the scanner's packets
                    out.write(block)
                    kept += found is not None
    return {"file": target.name, "packets": kept, "other_devices_removed": len(devices - scanners)}


def captures(paths: list, out: Path) -> int:
    name = time.strftime("optiscan-8300i-silverfast-%Y%m%d-%H%M%S")
    folder = out / name
    folder.mkdir(parents=True)
    for number, path in enumerate(paths, 1):
        try:
            found = scanner_packets(path, folder / f"{number:02d}-{re.sub(r'[^A-Za-z0-9._-]', '-', path.name)}")
        except (Failed, OSError) as e:
            print(f"  failed   {path}: {e}")
            return 1
        print(f"  {found['file']}: {found['packets']} packets of the scanner, {found['other_devices_removed']} other devices taken out")
    pack = pack_files(out / f"{name}.zip", name, sorted(folder.iterdir()))
    print(f"\nSend this file: {pack}")
    return 0


def pack_files(pack: Path, name: str, paths: list) -> Path:
    with zipfile.ZipFile(pack, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        for path in paths:
            z.write(path, f"{name}/{path.name}")
    return pack


# ---- measures of a strip read with the motor off ----

def strip_measures(data: bytes) -> dict:
    """Lines x pixels x 3 of the standing sensor: each colour's level, its noise from line to line (the median of the pixels) and
    the share of samples at full scale."""
    a = np.frombuffer(data, "<u2").reshape(-1, STRIP_PIXELS, 3).astype(np.float32)
    middle = a[:, STRIP_PIXELS // 8: -STRIP_PIXELS // 8]
    return {"level": np.median(middle, axis=(0, 1)).round(1).tolist(),
            "noise": np.median(middle.std(axis=0, ddof=1), axis=0).round(2).tolist(),
            "clipped": [round(float(v), 4) for v in (middle >= CLIPPED).mean(axis=(0, 1))]}


# ---- the run ----

class Quiet(logging.Formatter):
    """pyopticfilm's messages without the scanner's serial string."""

    def format(self, record):
        return re.sub(r"serial=('[^']*'|\"[^\"]*\"|\S+)", "serial=-", super().format(record))


class Collect(live.Run):
    prefix, what = "optiscan-8300i-data", "data collection"

    def __init__(self, args):
        self.args = args
        self.name = time.strftime(f"{self.prefix}-%Y%m%d-%H%M%S")
        self.out = args.out / self.name
        self.out.mkdir(parents=True)
        self.steps, self.stopped, self.pictures = [], "", 0
        self.serial = ""
        self.files, self.first, self.recorder, self.scanner, self.stopping = 0, None, None, None, False
        self.driver = of8300i.Driver(open_scanner=self.open_scanner, app_running=(lambda: None) if args.simulate else of8300i.other_app_running)

    # -- the scanner
    def open_scanner(self):
        """pyopticfilm's Scanner with the recorder between it and the device."""
        if self.scanner is not None:
            return self.scanner
        module = of8300i.pyopticfilm()
        calib = self.out / "calibration.json"  # a new one: nothing is taken over from scans made before
        if self.args.simulate:
            from pyopticfilm.usb.fake import mock_transport_for
            model = module.MODEL_8300I_SE
            self.recorder = Recorder(mock_transport_for(model), self.out)
            self.scanner = module.Scanner.open_fake(model, self.recorder, calib_cache=calib)
            return self.scanner
        from pyopticfilm.usb.device import UsbDeviceHandle, find_devices
        from pyopticfilm.usb.protocol import GenesysUsbProtocol

        found = [d for d in find_devices() if d.product_id == of8300i.PRODUCT_ID]
        if len(found) != 1:
            raise ScannerError(f"{len(found)} scanners {of8300i.NAME} on USB, one is needed")
        handle = UsbDeviceHandle.open(found[0].device_id)
        self.serial = str(getattr(handle.info, "serial_number", None) or "")
        self.recorder = Recorder(handle, self.out)
        self.scanner = module.Scanner(handle, GenesysUsbProtocol(self.recorder), calib_cache=calib)
        return self.scanner

    def close(self) -> None:
        """The lamp off, the scanner let go."""
        scanner, self.scanner, self.driver.scanner = self.scanner, None, None
        if scanner is not None:
            scanner.close()
        if self.recorder is not None:
            self.recorder.end()

    def recorded(self, title: str, name: str, fn, moves: bool = True) -> bool:
        """A step with a recording of its own. Any error of pyopticfilm's in it ends the part that moves."""
        def run():
            self.files += 1
            record = f"{self.files:02d}-{name}"
            self.recorder.begin(record)
            self.recorder.note(f"step {title}")
            try:
                found = fn() or {}
            except Failed:
                raise
            except Exception as e:  # pyopticfilm has errors of its own, and what they mean for the carriage is not known here
                if self.stopping:
                    raise KeyboardInterrupt from e
                raise ScannerError(f"{type(e).__name__}: {e}") from e
            finally:
                self.recorder.end()
            if self.stopping:  # Ctrl-C came as the scan was ending: there was nothing left to cancel
                raise KeyboardInterrupt
            return {**found, "recording": f"{record}.log"}
        return self.step(title, run, moves)

    def interrupted(self, *_):
        """Ctrl-C: a running scan is cancelled by pyopticfilm, which takes the carriage home; a second one ends at once."""
        if self.stopping or not self.driver._lock.locked():
            raise KeyboardInterrupt
        self.stopping = True
        print("\nStopping: the carriage goes home first ...", flush=True)
        self.driver.cancel()

    # -- the parts
    def preflight(self) -> dict:
        found = super().preflight()
        if "firmware" in found:
            found["bcd_device"] = found.pop("firmware")
        return found

    def opened(self) -> dict:
        try:
            self.open_scanner()
        except Failed:
            raise
        except Exception as e:
            raise ScannerError(f"{type(e).__name__}: {e}") from e
        return {}

    def cold(self) -> dict:
        """The registers as the scanner comes up. Read only: the one step in which nothing is written to the scanner."""
        scanner = self.open_scanner()
        registers = sorted({*scanner.model.init_regs, *STATUS_REGISTERS})
        values = {f"{r:03x}": f"{scanner.protocol.read_register(r):02x}" for r in registers}
        (self.out / "registers-cold.json").write_text(json.dumps(values, indent=0) + "\n")
        info = scanner._handle.info
        return {"registers": len(values), "status": values["101"], "firmware": firmware_of(getattr(info, "serial_number", ""))}

    def warm(self) -> dict:
        s = self.driver.connect()["decoded"]
        if not s["at_home"] or not s["lamp_on"]:
            raise ScannerError(f"after the warm-up the carriage is {'home' if s['at_home'] else 'not home'} and the lamp {'on' if s['lamp_on'] else 'off'}")
        return {"model": self.driver.model}

    def buttons(self) -> dict:
        """The interrupt bytes while the person presses the buttons of the scanner one after another."""
        print("    Press every button on the scanner once, from left to right, a second apart. You have 20 seconds.", flush=True)
        seen, end = [], time.monotonic() + (1 if self.args.yes else 20)
        while time.monotonic() < end:
            data = bytes(self.recorder.read_intr(timeout_ms=200))
            if data:
                seen.append(data.hex())
            elif self.args.simulate:
                time.sleep(0.1)
        return {"interrupts": seen, **({} if seen else {"result": LOOK, "note": "no button was seen"})}

    def scan_frame(self, film: bool = True, compare: bool = False, **options) -> dict:
        o = of8300i.check({"dpi": 1200, **options})
        with contextlib.redirect_stderr(io.StringIO()):  # pyopticfilm's progress bars
            image = self.driver.scan(o)
        if not self.driver.status()["decoded"]["at_home"]:
            raise ScannerError("the carriage is not home after the scan")
        found = {"options": of8300i.describe(o), **live.levels(image.rgb), "noise": live.noise(image.rgb)}
        if image.ir is not None:
            found["infrared"] = {"size": [image.ir.shape[1], image.ir.shape[0]],
                                 **dict(zip(("p1", "median", "p99"), np.percentile(image.ir[::4, ::4], (1, 50, 99)).round().tolist()))}
        elif o.infrared:
            raise Failed("the scan brought no infrared plane")
        if not self.args.no_pictures:
            found["picture"] = self.small(image.rgb, f"{o.dpi}-{o.exposure}{'-infrared' if o.infrared else ''}{'' if film else '-no-film'}")
        if compare and self.first is not None:
            found.update(live.alike(self.first, image.rgb))
        elif film and o == of8300i.Options(1200):
            self.first = image.rgb
        if film:
            live.check_levels(found, light=not self.args.simulate)
        return found

    def small(self, rgb: np.ndarray, what: str) -> str:
        """The frame as the sensor saw it (a negative stays one), small."""
        from PIL import Image

        step = max(1, max(rgb.shape[:2]) // 900)
        a = rgb[: rgb.shape[0] // step * step, : rgb.shape[1] // step * step]
        a = a.reshape(a.shape[0] // step, step, a.shape[1] // step, step, 3).mean(axis=(1, 3))
        self.pictures += 1
        name = f"picture-{self.pictures:02d}-{what}.jpg"
        Image.fromarray((np.clip(a / max(1.0, np.percentile(a, 99.5)), 0, 1) ** (1 / 2.2) * 255).astype(np.uint8)).save(self.out / name, quality=88)
        return name

    def standing(self, light: str) -> dict:
        """The motor off, the carriage at home: pyopticfilm's calibration strip read at other exposures and gains, one light a
        step ("lamp", "dark" or "infrared"), each added to standing.json.

        Before each the chip is set up anew (pyopticfilm's reinit_before_stationary_strips, as SilverFast does before strips
        that follow other work). Without it the first 8300i SE that ran this kit hung at the infrared's strips, after the lamp's
        at up to 60000: status 0xc9 (motor enabled, its power off) until the scanner was switched off (issue 2, 2026-12-21).
        The longest exposures come last in a step, so a hang there costs the least."""
        asic = self.scanner.asic
        model = asic.model
        table = self.out / "standing.json"
        rows = json.loads(table.read_text()) if table.exists() else []

        def strip(exposure: int, frontend) -> None:
            if not asic.is_at_home():
                raise ScannerError("the carriage is not at home: nothing more is read")
            asic.model = dataclasses.replace(model, exposure_lperiod=exposure)
            asic.apply_frontend(frontend)
            self.recorder.note(f"strip {light} exposure {exposure} gains {frontend.gains} offsets {frontend.offsets}")
            asic.acquire_shading_strip(resolution=STRIP_DPI, pixels=STRIP_PIXELS, lines=4, **STRIP_WINDOW)  # the lines that still hold the old light
            data = asic.acquire_shading_strip(resolution=STRIP_DPI, pixels=STRIP_PIXELS, lines=STRIP_LINES, **STRIP_WINDOW)
            rows.append({"light": light, "exposure": exposure, "gains": list(frontend.gains), **strip_measures(data)})

        def at(frontend, share: float):
            return dataclasses.replace(frontend, gains=tuple(int(g * share) for g in frontend.gains))

        asic.image_pass_since_init = True  # whatever came before: the set-up anew is never skipped here
        asic.reinit_before_stationary_strips()
        try:
            if light == "dark":
                asic.lamp_off()
                asic.set_scan_method("transparency")
                frontend = asic.search_afe(method="transparency", resolution=STRIP_DPI)
                asic.lamp_off()
                time.sleep(LAMP_SETTLE)
                for exposure in (LADDER[0], LADDER[-1]):
                    strip(exposure, frontend)
            else:
                frontend = asic.search_afe(method="infrared" if light == "infrared" else "transparency", resolution=STRIP_DPI)
                time.sleep(LAMP_SETTLE)
                strip(LADDER[0], frontend)  # at the gains found, and half of them
                strip(LADDER[0], at(frontend, 0.5))
                # the ladder at gain 0: at the gains found everything above the shortest exposure is clipped
                for exposure in LADDER[::2] if light == "infrared" else LADDER:
                    strip(exposure, at(frontend, 0))
                if light == "lamp":
                    strip(LADDER[0], at(frontend, 0))  # the first one again: how far the lamp has moved meanwhile
        finally:
            asic.model = model
            table.write_text(json.dumps(rows, indent=1) + "\n")
        asic.lamp_off()
        asic.set_scan_method("transparency")
        return {"strips": sum(r["light"] == light for r in rows), "table": "standing.json"}

    def standing_parts(self) -> None:
        print("    The rest is done with the motor off: about three minutes, nothing to do.")
        for light, title in (("lamp", "the lamp"), ("dark", "the dark"), ("infrared", "the infrared")):
            self.recorded(f"Motor off: {title} at other exposures and gains", f"standing-{light}", lambda light=light: self.standing(light))
        if any(s["result"] == FAILED and s["step"].startswith("Motor off") for s in self.steps):
            print("    The scanner stopped answering: switch it OFF, wait 30 seconds and switch it ON again before anything else.")

    def run(self) -> int:
        a = self.args
        print(__doc__.split("\n\n")[0] + f"\n\nEverything is written to {self.out}")
        log = logging.FileHandler(self.out / "pyopticfilm.log")
        log.setFormatter(Quiet("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger = logging.getLogger("pyopticfilm")
        logger.setLevel(logging.INFO)
        logger.addHandler(log)
        before = signal.signal(signal.SIGINT, self.interrupted)
        try:
            self.parts(a)
        except KeyboardInterrupt:
            print("\nEnded by Ctrl-C.")
            self.steps.append({"step": "The run", "result": FAILED, "note": "ended by Ctrl-C"})
        finally:
            signal.signal(signal.SIGINT, signal.SIG_IGN)  # the lamp goes off and the files are written whatever is pressed
            try:
                self.close()
            except Exception as e:
                self.steps.append({"step": "The scanner let go", "result": FAILED, "note": f"{type(e).__name__}: {e}"})
            logger.removeHandler(log)
            log.close()
            code = self.finish()
            signal.signal(signal.SIGINT, before)
        return code

    def parts(self, a) -> None:
        if a.only == "standing":
            self.wait("Quit SilverFast, VueScan and QuickScan Plus. Switch the scanner OFF, wait 30 seconds, switch it ON and wait until it is quiet.\n"
                      "Take the holder out: only the light is read, the carriage does not move.")
            if self.step("Before the start", self.preflight) and self.step("The scanner opened", self.opened):
                self.recorded("Warm-up", "warm-up", self.warm)
                self.standing_parts()
            return
        self.wait("Quit SilverFast, VueScan and QuickScan Plus. Switch the scanner OFF, wait 30 seconds, switch it ON and wait until it is quiet.\n"
                  "Put a strip of colour negative film in the holder and push the holder in so that a frame is in place. A frame with fine\n"
                  "detail is best. Do not clean the film: dust is wanted for the infrared.\n"
                  "Stay near the scanner: if it ever grinds or knocks, switch it off.")
        if not self.step("Before the start", self.preflight):
            return
        if not self.step("The scanner opened", self.opened):
            return
        self.recorded("The state after power-on (read only)", "cold", self.cold)
        self.recorded("Warm-up", "warm-up", self.warm)
        if self.stopped:
            return
        self.recorded("The buttons of the scanner", "buttons", self.buttons, moves=False)
        self.recorded("1200 dpi", "1200", self.scan_frame)
        if not self.stopped and self.question("Did the scanner sound normal, without grinding or knocking?") is False:
            self.stopped = "not tried: the person heard an unusual noise in the first scan"
            self.steps.append({"step": "The sound of the first scan", "result": FAILED, "note": "unusual noise"})
        for n in (2, 3):
            self.recorded(f"1200 dpi, the same frame again ({n})", f"1200-again-{n}", lambda: self.scan_frame(compare=True))
        self.recorded("1200 dpi, infrared", "1200-infrared", lambda: self.scan_frame(infrared=True))
        self.recorded("1200 dpi, the long exposure", "1200-long", lambda: self.scan_frame(exposure="fixed"))
        self.recorded("3600 dpi", "3600", lambda: self.scan_frame(dpi=3600))
        self.recorded("3600 dpi, infrared and the long exposure", "3600-infrared-long", lambda: self.scan_frame(dpi=3600, infrared=True, exposure="fixed"))
        for dpi in (1800, 2400, 7200) if a.full else ():
            self.recorded(f"{dpi} dpi", str(dpi), lambda dpi=dpi: self.scan_frame(dpi=dpi))
        if a.full:
            self.recorded("7200 dpi, infrared", "7200-infrared", lambda: self.scan_frame(dpi=7200, infrared=True))
        if not self.stopped:
            self.wait("Take the holder with the film out of the scanner: the next scan is of the light alone.")
        self.recorded("3600 dpi, no film", "3600-no-film", lambda: self.scan_frame(film=False, dpi=3600))
        self.standing_parts()

    def clean(self, text: str) -> str:
        """Without the home folder's name and without a serial string that is not a firmware's date."""
        if self.serial and firmware_of(self.serial) != self.serial.strip():
            text = text.replace(self.serial, "<serial>")
        return super().clean(text)

    def finish(self) -> int:
        self.write()
        for path in (self.out / "pyopticfilm.log", *self.out.glob("*-*.log")):
            if path.exists():  # the messages and error texts in them
                text = path.read_text(errors="replace")
                if (clean := self.clean(text)) != text:
                    path.write_text(clean)
        print("\nPacking (a few minutes) ...", flush=True)
        files = sorted(p for p in self.out.iterdir() if p.is_file())
        big = [p for p in files if p.suffix == ".bulk" and p.stat().st_size]
        small = [p for p in files if p.suffix != ".bulk"]
        report = pack_files(self.args.out / f"{self.name}-report.zip", self.name, small)
        data = pack_files(self.args.out / f"{self.name}-data.zip", self.name, big) if big else None
        failed = [s["step"] for s in self.steps if s["result"] == FAILED]
        skipped = sum(s["result"] == SKIPPED for s in self.steps)
        print(f"\n{'Failed: ' + ', '.join(failed) if failed else 'Nothing failed.'}{f' {skipped} steps were not tried.' if skipped else ''}\n"
              f"1. Attach this to the issue on GitHub: {report}")
        if data:
            print(f"2. Too big for GitHub, put it in a cloud folder and post the link: {data} ({data.stat().st_size / 1e9:.1f} GB)")
        print(f"The folder {self.out} can be deleted afterwards.")
        return 1 if failed else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--full", action="store_true", help="also 1800, 2400 and 7200 dpi (about half an hour more, 20 GB free)")
    parser.add_argument("--only", choices=["standing"], help="standing: only the part with the motor off (a few minutes, no film)")
    parser.add_argument("--capture", type=Path, nargs="+", metavar="FILE", help="pcapng recordings of SilverFast: keep the scanner's packets only and pack them; no scanner is needed")
    parser.add_argument("--simulate", action="store_true", help="pyopticfilm's simulated 8300i SE instead of a scanner")
    parser.add_argument("--yes", action="store_true", help="ask nothing (only with --simulate)")
    parser.add_argument("--no-pictures", action="store_true", help="no small pictures in the report; the recordings still hold the frames")
    parser.add_argument("--out", type=Path, default=Path.home(), help="where the files go (default: the home folder)")
    args = parser.parse_args(argv)
    if args.yes and not args.simulate:
        parser.error("--yes goes with --simulate: a live scanner needs a person beside it")
    args.out = args.out.expanduser().resolve()
    if args.capture:
        return captures(args.capture, args.out)
    live.FREE_GB, live.FREE_GB_FULL = FREE_GB, FREE_GB_FULL
    try:
        return Collect(args).run()
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
