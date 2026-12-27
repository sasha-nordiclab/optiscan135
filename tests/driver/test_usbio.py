"""optiscan/plustek/chip/usbio.py without a scanner: the guard against motion (check_no_motion), what UsbIo refuses to send
before anything reaches the device, the state check of why_not_writable, and how it reads replies. A fake device
takes the place of the USB device."""

import unittest

import usb.core

from optiscan.plustek.chip import usbio
from optiscan.plustek.chip.usbio import MotionRefused, ProtocolError, check_no_motion

SET = 0x83


class Fake:
    """A device that keeps what it is sent and answers the reads from a script."""

    idVendor, idProduct, bcdDevice = 0x07B3, 0x1422, 0x0100

    def __init__(self, reply=bytes([0x00, 0x55]), short=False, interrupt=None):
        self.reply, self.short, self.interrupt, self.sent = reply, short, interrupt, []

    def ctrl_transfer(self, kind, request, value, index, data, timeout=None):
        self.sent.append((kind, request, value, index, data))
        if kind & 0x80:
            return self.reply
        return len(data) - 1 if self.short else len(data)

    def write(self, endpoint, data, timeout=None):
        self.sent.append(("bulk", endpoint, data))
        return len(data) - 1 if self.short else len(data)

    def read(self, endpoint, length, timeout=None):
        if isinstance(self.interrupt, Exception):
            raise self.interrupt
        return self.interrupt


class CheckNoMotion(unittest.TestCase):
    def refused(self, value, data, **kw):
        with self.assertRaises(MotionRefused):
            check_no_motion(value, bytes(data), **kw)

    def test_register_writes_that_start_the_motor(self):
        self.refused(SET, [0x0F, 0x01])
        self.refused(SET, [0x0F, 0xFF])
        self.refused(SET, [0x10, 0x00, 0x0F, 0x02])           # in a longer list
        check_no_motion(SET, bytes([0x0F, 0x00]))             # a zero stops, and may be sent
        check_no_motion(SET, bytes([0x0F, 0x01]), allow_motor_start=True)

    def test_register_writes_that_start_a_scan(self):
        self.refused(SET, [0x01, 0x01])
        self.refused(SET, [0x01, 0x23])                       # any value with bit 0
        self.refused(SET, [0x02, 0x00, 0x01, 0x03])
        check_no_motion(SET, bytes([0x01, 0x22]))             # the value of the idle register: bit 0 clear
        check_no_motion(SET, bytes([0x01, 0x00]))
        check_no_motion(SET, bytes([0x01, 0x01]), allow_scan_start=True)

    def test_each_permission_opens_only_its_own_register(self):
        self.refused(SET, [0x0F, 0x01], allow_scan_start=True)
        self.refused(SET, [0x01, 0x01], allow_motor_start=True)
        check_no_motion(SET, bytes([0x0F, 0x01, 0x01, 0x01]), allow_motor_start=True, allow_scan_start=True)

    def test_the_high_registers_have_no_motor_or_scan(self):
        check_no_motion(0x100 | SET, bytes([0x0F, 0x01, 0x01, 0x01]))     # 0x10f, 0x101: other registers

    def test_what_may_be_sent_besides_register_writes(self):
        for value in (0x8C, 0x8D, 0x18C):                      # end of buffer access, end of read
            check_no_motion(value, b"")
            check_no_motion(value, b"anything at all")
        check_no_motion(0x82, bytes(8))                        # the setup of a bulk transfer

    def test_a_bulk_setup_of_the_wrong_size(self):
        for size in (0, 7, 9):
            with self.subTest(size=size), self.assertRaises(ValueError):
                check_no_motion(0x82, bytes(size))

    def test_a_register_list_of_odd_length(self):
        for data in (bytes([0x10]), bytes([0x10, 0x00, 0x11])):
            with self.subTest(data=data), self.assertRaises(ValueError):
                check_no_motion(SET, data)
        # what the code does: the length is looked at before the motor register, so an odd list is a ValueError
        with self.assertRaises(ValueError):
            check_no_motion(SET, bytes([0x0F, 0x01, 0x00]))

    def test_any_other_request(self):
        for value in (0x00, 0x80, 0x81, 0x84, 0x8E, 0x8F, 0xFF):
            with self.subTest(value=value):
                self.refused(value, [0x0F, 0x00])

    def test_only_the_low_byte_of_the_value_names_the_request(self):
        check_no_motion(0x7700 | SET, bytes([0x10, 0x00]))
        self.refused(0x7600 | SET, [0x0F, 0x01])
        self.refused(0x7600 | SET, [0x01, 0x01])


class UsbIoRefusals(unittest.TestCase):
    def test_a_refused_write_sends_nothing(self):
        dev = Fake()
        scanner = usbio.UsbIo(dev)
        with self.assertRaises(MotionRefused):
            scanner.control_out(SET, 0, bytes([0x0F, 0x01]))
        with self.assertRaises(MotionRefused):
            scanner.control_out(SET, 0, bytes([0x01, 0x01]))
        with self.assertRaises(MotionRefused):
            scanner.control_out(0x90, 0, b"")
        self.assertEqual(dev.sent, [])

    def test_the_permission_reaches_the_guard_and_the_write(self):
        dev = Fake()
        usbio.UsbIo(dev).control_out(SET, 0, bytes([0x0F, 0x01]), allow_motor_start=True)
        self.assertEqual(dev.sent, [(0x40, 0xA0, SET, 0, bytes([0x0F, 0x01]))])

    def test_a_short_write(self):
        with self.assertRaises(ProtocolError):
            usbio.UsbIo(Fake(short=True)).control_out(SET, 0, bytes([0x10, 0x00]))
        with self.assertRaises(ProtocolError):
            usbio.UsbIo(Fake(short=True)).bulk_out(b"12345678")

    def test_a_read_in_the_range_of_the_registers_only(self):
        dev = Fake()
        scanner = usbio.UsbIo(dev)
        for reg in (-1, 0x200):
            with self.assertRaises(ValueError):
                scanner.read_reg(reg)
        self.assertEqual(dev.sent, [])
        self.assertEqual(scanner.read_reg(0x1FF), 0x00)
        self.assertEqual(dev.sent[0][2:4], (0x100 | 0x8E, 0xFF22))

    def test_a_reply_that_is_not_an_acknowledged_value(self):
        for reply in (bytes([0x12, 0x00]), bytes([0x12]), bytes([0x12, 0x55, 0x00]), b""):
            with self.subTest(reply=reply), self.assertRaises(ProtocolError):
                usbio.UsbIo(Fake(reply=reply)).read_reg(0x01)
        with self.assertRaises(ProtocolError):
            usbio.UsbIo(Fake(reply=b"")).read_gpio()

    def test_control_in_reads_only_the_register_family(self):
        scanner = usbio.UsbIo(Fake())
        self.assertEqual(scanner.control_in(0x8E, 0x0122, 2), bytes([0, 0x55]))
        with self.assertRaises(ValueError):
            scanner.control_in(0x8B, 0, 2)     # the vendor's flash request is never sent (CLAUDE.md)

    def test_the_interrupt_endpoint(self):
        self.assertIsNone(usbio.UsbIo(Fake(interrupt=usb.core.USBTimeoutError("timeout"))).read_interrupt(10))
        self.assertIsNone(usbio.UsbIo(Fake(interrupt=[])).read_interrupt(10))
        self.assertEqual(usbio.UsbIo(Fake(interrupt=[0x08])).read_interrupt(10), 0x08)

    def test_image_data_that_stops_short(self):
        with self.assertRaises(ProtocolError) as raised:
            usbio.UsbIo(Fake(interrupt=b"")).bulk_in(10)
        self.assertIn("0 of 10", str(raised.exception))
        self.assertEqual(usbio.UsbIo(Fake(interrupt=b"abc")).bulk_in(3), b"abc")


class WhyNotWritable(unittest.TestCase):
    def test_the_power_on_state_with_a_holder_is_quiet(self):
        self.assertIsNone(usbio.why_not_writable(0x00, 0x00, 0x48))

    def test_each_reason(self):
        self.assertIn("motor is running", usbio.why_not_writable(0x00, 0x00, 0x49))
        self.assertIn("no holder", usbio.why_not_writable(0x00, 0x00, 0x40))
        self.assertIn("power-on state", usbio.why_not_writable(0x01, 0x00, 0x48))
        self.assertIn("power-on state", usbio.why_not_writable(0x00, 0x22, 0x48))

    def test_the_motor_comes_first(self):
        self.assertIn("motor is running", usbio.why_not_writable(0x01, 0x22, 0x01))


if __name__ == "__main__":
    unittest.main()
