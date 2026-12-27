"""Finds libusb 1.0, the library pyusb talks to a scanner through, wherever this computer keeps it."""

from __future__ import annotations

import usb.backend.libusb1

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
