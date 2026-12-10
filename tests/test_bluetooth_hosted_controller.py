"""
bluetooth.BLE().active(True) must start Bluetooth on an ESP32-P4 whose
ESP32-C6 co-processor runs esp_hosted 2.5.2 or newer.

From esp_hosted 2.5.2 on, the C6 keeps its Bluetooth controller off until the
host turns it on with esp_hosted_bt_controller_init() and
esp_hosted_bt_controller_enable(). MicroPython 1.27 never makes those calls, so
NimBLE never synced and active(True) raised OSError(ETIMEDOUT) after 2 s. This
was seen on a Waveshare ESP32-P4-WIFI6-Touch-LCD-4.3 whose C6 runs esp_hosted
2.7.0. With patches/micropython_hosted_bt_controller.patch, active(True) turns
the controller on when the C6 reports 2.5.2 or newer, and active(False) turns
it off again.

Older C6 firmware starts the controller by itself. There the patch only asks
for the firmware version (up to 1 s, once per boot), and these tests pass with
or without it. On the official 0.23.1 firmware with a 2.7.0 C6, the first test
failed and the board reset during the second (an interrupt watchdog timeout
when active(True) was called again after the timed-out start).

Device only, on a board with an esp_hosted co-processor (the `hosted` module):
    ./scripts/test_runner.py tests/test_bluetooth_hosted_controller.py --ondevice
"""

import sys
import time
import unittest

try:
    import bluetooth
    import hosted  # noqa: F401  (only on boards with an esp_hosted co-processor)
except ImportError:
    bluetooth = None

_ON_DEVICE = sys.platform == "esp32" and bluetooth is not None

_IRQ_SCAN_DONE = 6
_CYCLES = 3


def _start_ble(ble):
    """Return None if active(True) worked, else the OSError's errno."""
    try:
        ble.active(True)
    except OSError as e:
        return e.errno
    return None


class TestBluetoothHostedController(unittest.TestCase):

    def setUp(self):
        self.ble = bluetooth.BLE() if _ON_DEVICE else None
        self.scan_done = False

    def tearDown(self):
        if self.ble is not None:
            self.ble.irq(None)
            self.ble.active(False)

    def _irq(self, event, data):
        if event == _IRQ_SCAN_DONE:
            self.scan_done = True

    @unittest.skipUnless(_ON_DEVICE, "needs an ESP32 with an esp_hosted co-processor")
    def test_active_starts_bluetooth_and_scans(self):
        self.assertIsNone(_start_ble(self.ble), "active(True) failed: the co-processor's Bluetooth controller is off")
        self.assertTrue(self.ble.active())
        self.assertEqual(len(self.ble.config("mac")[1]), 6)

        # A scan needs the controller itself, not just the host's sync, and
        # reports the end of the scan even when no device is in range.
        self.ble.irq(self._irq)
        self.ble.gap_scan(1000, 30000, 30000)
        start = time.ticks_ms()
        while not self.scan_done and time.ticks_diff(time.ticks_ms(), start) < 5000:
            time.sleep_ms(50)
        self.assertTrue(self.scan_done, "the scan never finished")

    @unittest.skipUnless(_ON_DEVICE, "needs an ESP32 with an esp_hosted co-processor")
    def test_bluetooth_starts_again_after_active_false(self):
        for cycle in range(_CYCLES):
            self.assertIsNone(_start_ble(self.ble), "active(True) failed in cycle %d" % cycle)
            self.assertTrue(self.ble.active())
            self.ble.active(False)
            self.assertFalse(self.ble.active())
