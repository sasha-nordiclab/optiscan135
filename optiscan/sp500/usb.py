"""The SP-500's USB pipes through libusb: three of its five endpoints, high speed only, no control requests of its own.

The pipe for long messages to the scanner (0x01) and the interrupt endpoint (0x85, nobody knows what for) are left alone.
The device is never reset; its configuration is set only when it has none, as macOS leaves it."""

from __future__ import annotations

import errno
import time

import usb.core
import usb.util

from optiscan.core.libusb import find_backend
from .link import MESSAGE_OUT, PACKET, Disconnected, LinkError, Timeout

VENDOR_ID, PRODUCT_ID = 0x04CB, 0x6121
CLAIM_TIME = 0.5  # seconds macOS may take to show an interface after the configuration was set


class NotFound(LinkError):
    """No scanner that can be used on USB, or not yet."""


class Usb:
    def __init__(self, dev: usb.core.Device):
        self.dev = dev

    @classmethod
    def open(cls) -> Usb:
        found = list(usb.core.find(find_all=True, idVendor=VENDOR_ID, idProduct=PRODUCT_ID, backend=find_backend()))
        if not found:
            raise NotFound(f"no Frontier SP-500 on USB ({VENDOR_ID:04x}:{PRODUCT_ID:04x}): switched off or unplugged")
        if len(found) > 1:
            raise NotFound("more than one Frontier SP-500 on USB: leave one plugged in")
        dev = found[0]
        if dev.speed is not None and dev.speed < usb.util.SPEED_HIGH:
            raise NotFound("the scanner is connected at full speed and needs high speed (USB 2.0): another port or cable, no old hub")
        self = cls(dev)
        try:
            self._claim()
        except usb.core.USBError as e:
            self.close()
            raise NotFound(f"the scanner is on USB, but another program holds it or access is not allowed: {e}") from e
        return self

    def _claim(self) -> None:
        try:
            self.dev.get_active_configuration()
        except usb.core.USBError:
            self.dev.set_configuration()
        until = time.monotonic() + CLAIM_TIME
        while True:
            try:
                usb.util.claim_interface(self.dev, 0)
                return
            except usb.core.USBError as e:
                if e.errno in (errno.EACCES, errno.EBUSY) or time.monotonic() > until:
                    raise
                time.sleep(0.05)

    def close(self) -> None:
        usb.util.dispose_resources(self.dev)

    def write(self, endpoint: int, data: bytes, seconds: float) -> None:
        if endpoint != MESSAGE_OUT or not 0 < len(data) < PACKET:
            raise LinkError(f"not written: {len(data)} bytes to endpoint {endpoint:#04x}")
        try:
            sent = self.dev.write(endpoint, data, _milliseconds(seconds))
        except usb.core.USBError as e:
            raise _error(e, "write") from e
        if sent != len(data):
            raise LinkError(f"{sent} of {len(data)} bytes were written")

    def read(self, endpoint: int, size: int, seconds: float) -> bytes:
        whole = -(-size // PACKET) * PACKET  # a buffer that ends inside a packet is an error to libusb when more comes
        try:
            data = bytes(self.dev.read(endpoint, whole, _milliseconds(seconds)))
        except usb.core.USBError as e:
            raise _error(e, "read") from e
        if len(data) > size:
            raise LinkError(f"{len(data)} bytes came where {size} were expected")
        return data


def _milliseconds(seconds: float) -> int:
    return max(1, round(seconds * 1000))  # 0 is "for ever" to libusb


def _error(e: usb.core.USBError, what: str) -> LinkError:
    if isinstance(e, usb.core.USBTimeoutError):
        return Timeout(f"USB {what}: nothing in the time given")
    if e.errno in (errno.ENODEV, errno.ENXIO):
        return Disconnected("the scanner is gone from USB")
    return LinkError(f"USB {what}: {e}")
