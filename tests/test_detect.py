"""Which scanner is on USB (optiscan/detect.py): by its product id alone, with nothing opened."""

import unittest

from optiscan import detect, models


class Device:
    """A device of the bus that fails on anything but its ids: looking must not open it."""

    def __init__(self, product_id, revision=0x0702):
        self.idVendor, self.idProduct, self.bcdDevice = models.VENDOR_ID, product_id, revision

    def __getattr__(self, name):
        raise AssertionError(f"the scanner was touched: {name}")


def look(*ids):
    return detect.on_usb(lambda: [Device(i) for i in ids])


class Detect(unittest.TestCase):
    def test_every_known_model_has_its_route(self):
        routes = {i: detect.identify(i).route for i in (0x1422, 0x1436, 0x181F, 0x1825, 0x9999)}
        self.assertEqual(routes, {0x1422: detect.OWN, 0x1436: detect.READ_ONLY, 0x181F: detect.PYOPTICFILM,
                                  0x1825: detect.NAMED, 0x9999: detect.UNKNOWN})

    def test_no_id_is_in_two_tables(self):
        tables = (models.MODELS, models.ELSEWHERE, models.NAMED)
        self.assertEqual(sum(map(len, tables)), len(set().union(*tables)))

    def test_only_the_135_goes_to_our_own_driver(self):
        ids = [*models.MODELS, *models.ELSEWHERE, *models.NAMED, 0x9999]
        self.assertEqual([i for i in ids if detect.identify(i).route == detect.OWN], [0x1422])

    def test_the_135_comes_first_and_the_8300i_next(self):
        found = look(0x1825, 0x181F, 0x1436, 0x1422)
        self.assertEqual([f.product_id for f in found], [0x1422, 0x181F, 0x1436, 0x1825])
        self.assertEqual(detect.choose(found).product_id, 0x1422)
        self.assertEqual(detect.choose(look(0x1436, 0x181F)).product_id, 0x181F)

    def test_nothing_to_scan_with(self):
        self.assertIsNone(detect.choose(look()))
        self.assertIsNone(detect.choose(look(0x1436, 0x1825, 0x9999)))

    def test_the_sentence_names_model_and_id(self):
        self.assertEqual(detect.describe(look(0x181F)[0]), "OpticFilm 8300i (07b3:181f): scanned through pyopticfilm")


if __name__ == "__main__":
    unittest.main()
