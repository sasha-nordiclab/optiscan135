"""USB transport for the Plustek OpticFilm 135 (07b3:1422); the OpticFilm 135i
(07b3:1436) is found too, for reading only (optiscan/models.py).

Control transfers on endpoint 0 (register reads, GPIO read, vendor control-OUT
writes), bulk OUT on endpoint 0x02 for table uploads and reads of the interrupt
endpoint 0x83. Bulk needs interface 0
claimed and a configuration set. It never resets the device.

Writes pass through a motion guard: a transfer that would start the motor
(reg 0x0F non-zero) or a scan (reg 0x01 bit 0) is refused, and so are the SPI
flash and reset requests (wValue 0x8B). Only optiscan/sequence.py lifts the motor part
of the guard, for the starts of the vendor's start-up and load moves, and
optiscan/calibrate.py both parts, for the single-line calibration scans (motor
power off).

Wire format, from the vendor macOS driver (ScanApi.framework, CIOUSB::ReadReg)
and matching the OpticFilm 135i notes in cgillinger/opticfilm135i-linux:

    register read   bmRequestType 0xC0, wValue (reg & 0x100) | 0x8E,
                    wIndex ((reg & 0xFF) << 8) | 0x22, 2 bytes back:
                    [value, 0x55]
    GPIO read       bmRequestType 0xC0, wValue 0x8A, wIndex 0x26FE, 1 byte back

bRequest: the vendor macOS driver sends 0xA0 for everything, the vendor Windows
driver (per the 135i captures) sends 0x04 for register reads and 0x0C for
one-byte reads. See docs/protocol.md.
"""

from __future__ import annotations

import usb.backend.libusb1
import usb.core
import usb.util

from . import models
from .sequence import BREQUEST

try:  # optional: bundles its own libusb (extra "bundled-libusb")
    import libusb_package
except ImportError:  # pragma: no cover - depends on the environment
    libusb_package = None

_LIBUSB_CANDIDATES = (
    "/opt/homebrew/lib/libusb-1.0.dylib",
    "/usr/local/lib/libusb-1.0.dylib",
)


class LibusbNotFound(Exception):
    pass


def find_backend():
    """The libusb 1.0 backend for pyusb.

    Order: the libusb-package bundle if that package is installed; pyusb's own
    lookup; the Homebrew paths (ctypes does not search /opt/homebrew/lib).
    """
    get_backend = usb.backend.libusb1.get_backend
    if libusb_package is not None:
        backend = get_backend(find_library=libusb_package.find_library)
        if backend is not None:
            return backend
    backend = get_backend()
    if backend is not None:
        return backend
    for path in _LIBUSB_CANDIDATES:
        backend = get_backend(find_library=lambda _name, path=path: path)
        if backend is not None:
            return backend
    raise LibusbNotFound(
        "libusb 1.0 not found: install it with `brew install libusb` (macOS), "
        "`sudo apt install libusb-1.0-0` (Debian, Ubuntu) or `pip install libusb-package` (any system)"
    )

VENDOR_ID = models.VENDOR_ID
PRODUCT_ID = models.OF135.product_id

_IN = 0xC0
_VALUE_GET_REGISTER = 0x8E
_VALUE_GPIO_READ = 0x8A
_INDEX_GPIO = 0x26FE
_ACK = 0x55
_TIMEOUT_MS = 1000

_OUT = 0x40
_BREQUEST_OUT = BREQUEST  # what the vendor macOS driver sends; traced on this model
_VALUE_SET_REGISTER = 0x83
_VALUE_BULK_SETUP = 0x82  # 8 bytes: address and length of the bulk data to come
_VALUE_BUF_ENDACCESS = 0x8C
_VALUE_END_READ = 0x8D  # end of a read transaction
REG_SCAN, REG_MOVE = 0x01, 0x0F
EP_BULK_OUT = 0x02
EP_BULK_IN = 0x81
EP_INTERRUPT = 0x83


class ScannerNotFound(Exception):
    pass


class ProtocolError(Exception):
    pass


class MotionRefused(Exception):
    pass


def check_no_motion(
    value: int, data: bytes, allow_motor_start: bool = False, allow_scan_start: bool = False
) -> None:
    """Raise unless the control-OUT transfer is one this driver may send."""
    base = value & 0xFF
    if base in (_VALUE_BUF_ENDACCESS, _VALUE_END_READ):
        return
    if base == _VALUE_BULK_SETUP:
        if len(data) != 8:
            raise ValueError("bulk setup must be 8 bytes")
        return
    if base != _VALUE_SET_REGISTER:
        raise MotionRefused(f"request wValue={value:#06x} is not allowed")
    if len(data) % 2:
        raise ValueError("register data must be (register, value) pairs")
    if value & 0x100:
        return  # registers 0x100-0x1FF: no motor or scan control there
    for reg, val in zip(data[0::2], data[1::2]):
        if reg == REG_MOVE and val and not allow_motor_start:
            raise MotionRefused("write to reg 0x0F would start the motor")
        if reg == REG_SCAN and val & 0x01 and not allow_scan_start:
            raise MotionRefused("write to reg 0x01 would start a scan")


def why_not_writable(gpio: int, reg01: int, reg101: int) -> str | None:
    """Reason not to write registers in this state, or None if writing is known
    to be quiet.

    The start-up block has been sent without any motion only from the state
    right after power-on with the loader sensor bit set (gpio 00, reg 0x01 = 00,
    reg 0x101 = 48). Sent again to a scanner that was initialised with a holder
    and then lost it, with no power cycle in between, it makes the motor run on
    its own; the vendor application does the same (docs/protocol.md, "Safety").
    """
    if reg101 & 0x01:
        return "the motor is running (reg 0x101 bit 0)"
    if not reg101 & 0x08:
        return (
            "no holder at the slot (reg 0x101 = %02x): the start-up block can "
            "make the scanner run its motor in this state" % reg101
        )
    if gpio != 0x00 or reg01 != 0x00:
        return (
            "the scanner is not in its power-on state (gpio %02x, reg 0x01 = %02x); "
            "switch it off and on first" % (gpio, reg01)
        )
    return None


class UsbIo:
    def __init__(self, dev: usb.core.Device):
        self.dev = dev
        try:
            self.model = models.by_product(dev.idProduct)
        except KeyError:
            raise ScannerNotFound(f"USB device {dev.idVendor:04x}:{dev.idProduct:04x} is not a scanner this driver knows") from None

    def _writable(self) -> None:
        if not self.model.writable:
            raise MotionRefused(models.NOT_WRITABLE % self.model.name)

    @classmethod
    def open(cls) -> "UsbIo":
        backend = find_backend()
        found = [
            d for d in usb.core.find(find_all=True, idVendor=VENDOR_ID, backend=backend)
            if d.idProduct in models.MODELS
        ]
        if not found:
            other = [
                d for d in usb.core.find(find_all=True, idVendor=VENDOR_ID, backend=backend)
                if d.idProduct in models.ELSEWHERE
            ]
            if other:  # not opened: only the ids of the bus were read
                model, how = models.ELSEWHERE[other[0].idProduct]
                raise ScannerNotFound(f"no OpticFilm 135 on USB; the {model.name} there is scanned through {how}")
            raise ScannerNotFound(
                "no scanner on USB (%s; powered off, asleep or unplugged)"
                % ", ".join(f"{VENDOR_ID:04x}:{p:04x}" for p in models.MODELS)
            )
        if len(found) > 1:
            raise ScannerNotFound("more than one scanner on USB: leave one plugged in")
        dev = found[0]
        return cls(dev)

    def close(self) -> None:
        usb.util.dispose_resources(self.dev)

    def read_reg(self, reg: int, brequest: int = 0x04) -> int:
        """Read one ASIC register (0x000-0x1FF)."""
        if not 0 <= reg <= 0x1FF:
            raise ValueError(f"register out of range: {reg:#x}")
        reply = bytes(
            self.dev.ctrl_transfer(
                _IN,
                brequest,
                (reg & 0x100) | _VALUE_GET_REGISTER,
                ((reg & 0xFF) << 8) | 0x22,
                2,
                timeout=_TIMEOUT_MS,
            )
        )
        if len(reply) != 2 or reply[1] != _ACK:
            raise ProtocolError(f"reg {reg:#05x}: unexpected reply {reply.hex()}")
        return reply[0]

    def read_gpio(self, brequest: int = 0x0C) -> int:
        reply = bytes(
            self.dev.ctrl_transfer(
                _IN, brequest, _VALUE_GPIO_READ, _INDEX_GPIO, 1, timeout=_TIMEOUT_MS
            )
        )
        if len(reply) != 1:
            raise ProtocolError(f"gpio: unexpected reply {reply.hex()}")
        return reply[0]

    def control_in(self, value: int, index: int, length: int, brequest: int = BREQUEST) -> bytes:
        """One vendor control-IN transfer of the register-read family (wValue 0x8E)."""
        if value & 0xFF != _VALUE_GET_REGISTER:
            raise ValueError(f"read wValue={value:#06x} is not allowed")
        return bytes(
            self.dev.ctrl_transfer(_IN, brequest, value, index, length, timeout=_TIMEOUT_MS)
        )

    def open_like_vendor(self) -> None:
        """What the vendor driver does before its first transfer: configuration
        1, interface 0 (its calls are in captures/2026-12-07-relaunch)."""
        self._writable()
        self.dev.set_configuration(1)
        usb.util.claim_interface(self.dev, 0)

    def join(self) -> None:
        """Take interface 0 of a scanner that an earlier run already configured,
        without setting the configuration again."""
        self.dev.get_active_configuration()
        usb.util.claim_interface(self.dev, 0)

    def read_interrupt(self, timeout_ms: int) -> int | None:
        """One byte from the interrupt endpoint, or None if none came in time."""
        try:
            data = self.dev.read(EP_INTERRUPT, 1, timeout=timeout_ms)
        except usb.core.USBTimeoutError:
            return None
        return data[0] if len(data) else None

    def bulk_out(self, data: bytes) -> None:
        self._writable()
        sent = self.dev.write(EP_BULK_OUT, data, timeout=_TIMEOUT_MS)
        if sent != len(data):
            raise ProtocolError(f"short bulk write: {sent} of {len(data)} bytes")

    def bulk_in(self, length: int, timeout_ms: int = 5000) -> bytes:
        """Read `length` bytes of image data from endpoint 0x81."""
        data = bytearray()
        while len(data) < length:
            got = self.dev.read(EP_BULK_IN, length - len(data), timeout=timeout_ms)
            if not len(got):
                raise ProtocolError(f"image data ended after {len(data)} of {length} bytes")
            data += bytes(got)
        return bytes(data)

    def control_out(
        self,
        value: int,
        index: int,
        data: bytes,
        allow_motor_start: bool = False,
        allow_scan_start: bool = False,
    ) -> None:
        """Send one vendor control-OUT transfer, after the motion guard."""
        self._writable()
        check_no_motion(value, data, allow_motor_start, allow_scan_start)
        sent = self.dev.ctrl_transfer(
            _OUT, _BREQUEST_OUT, value, index, data, timeout=_TIMEOUT_MS
        )
        if sent != len(data):
            raise ProtocolError(f"short write: {sent} of {len(data)} bytes")
