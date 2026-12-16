"""Which scanner is on USB, and what drives it: the ids on the bus are read, no scanner is opened and nothing is sent.

Every Plustek scanner has the vendor id 07b3; the product id says the model (optiscan/models.py). `route` is what
OptiScan does with it:

    OWN          this package's driver scans it (OpticFilm 135)
    READ_ONLY    this package's driver only reads its state (OpticFilm 135i)
    PYOPTICFILM  scanned through pyopticfilm, optiscan/of8300i.py (OpticFilm 8300i)
    NAMED        known by name, not scanned

The sequences of one model are never sent to another: the route is chosen from the product id alone, before anything is
opened, and an id that is not in models.py has the route UNKNOWN.
"""

from __future__ import annotations

from typing import NamedTuple

from . import models

OWN, READ_ONLY, PYOPTICFILM, NAMED, UNKNOWN = "own", "read only", "pyopticfilm", "named", "unknown"
SCANS = (OWN, PYOPTICFILM)  # the routes that scan, in the order Connect prefers them


class Found(NamedTuple):
    name: str
    product_id: int
    route: str
    revision: int = 0  # bcdDevice, the firmware's number

    @property
    def usb_id(self) -> str:
        return f"{models.VENDOR_ID:04x}:{self.product_id:04x}"


def identify(product_id: int, revision: int = 0) -> Found:
    """The scanner with this product id of Plustek's."""
    if product_id in models.MODELS:
        model = models.MODELS[product_id]
        return Found(model.name, product_id, OWN if model.writable else READ_ONLY, revision)
    if product_id in models.ELSEWHERE:
        return Found(models.ELSEWHERE[product_id][0].name, product_id, PYOPTICFILM, revision)
    if product_id in models.NAMED:
        return Found(models.NAMED[product_id], product_id, NAMED, revision)
    return Found("Plustek scanner", product_id, UNKNOWN, revision)


def on_usb(find=None) -> list[Found]:
    """The Plustek scanners on USB, the ones OptiScan scans first. `find` is for the tests. LibusbNotFound when there is
    no libusb."""
    if find is None:
        import usb.core

        from .usbio import find_backend
        backend = find_backend()

        def find():
            return usb.core.find(find_all=True, idVendor=models.VENDOR_ID, backend=backend)
    order = (OWN, PYOPTICFILM, READ_ONLY, NAMED, UNKNOWN)
    found = [identify(d.idProduct, getattr(d, "bcdDevice", 0) or 0) for d in find()]
    return sorted(found, key=lambda f: order.index(f.route))


def choose(found: list[Found]) -> Found | None:
    """The scanner Connect goes to: the first that OptiScan scans (a 135 before an 8300i); None when there is none."""
    return next((f for f in found if f.route in SCANS), None)


def describe(f: Found) -> str:
    """What OptiScan does with this scanner, in a sentence."""
    what = {
        OWN: "scanned by OptiScan's own driver",
        READ_ONLY: "only its state can be read, OptiScan does not scan with it yet",
        PYOPTICFILM: "scanned through pyopticfilm",
        NAMED: "OptiScan knows its name but does not scan with it",
        UNKNOWN: "OptiScan does not know this model",
    }[f.route]
    return f"{f.name} ({f.usb_id}): {what}"
