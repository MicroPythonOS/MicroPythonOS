"""On-device single-board tests for BLEManager (no second device needed).

Desktop builds skip every test:
    ./scripts/test_runner.py tests/test_ble_manager_ondevice.py --ondevice
"""

import sys
import time
import unittest

from mpos import BLEManager

try:
    import bluetooth
    HAS_BLE = True
except ImportError:
    bluetooth = None
    HAS_BLE = False

_ON_DEVICE = sys.platform == "esp32" and HAS_BLE


class TestBLEManagerOnDevice(unittest.TestCase):
    def setUp(self):
        BLEManager.Simulation.reset()

    def tearDown(self):
        BLEManager.Simulation.reset()

    @unittest.skipUnless(_ON_DEVICE, "needs an ESP32 with the bluetooth module")
    def test_activate_scan_and_advertise(self):
        BLEManager.activate()
        self.assertTrue(BLEManager.is_active())
        _, mac = BLEManager.get_ble().config("mac")
        self.assertEqual(len(mac), 6)

        events = []

        def handler(event, data):
            events.append(event)

        BLEManager.register_irq(handler)
        BLEManager.start_scan(duration_ms=500, interval_us=30000, window_us=30000, active=False)
        deadline = time.ticks_add(time.ticks_ms(), 5000)
        while BLEManager.IRQ_SCAN_DONE not in events and time.ticks_diff(deadline, time.ticks_ms()) > 0:
            time.sleep_ms(50)
        self.assertIn(BLEManager.IRQ_SCAN_DONE, events)
        BLEManager.stop_scan()

        BLEManager.start_advertising(name="MPOS-Test", connectable=True)
        self.assertTrue(BLEManager.is_advertising())
        BLEManager.stop_advertising()
        self.assertFalse(BLEManager.is_advertising())
        BLEManager.deactivate()
        self.assertFalse(BLEManager.is_active())

    @unittest.skipUnless(_ON_DEVICE, "needs an ESP32 with the bluetooth module")
    def test_gatt_server_register_and_self_heal(self):
        BLEManager.activate()
        server = BLEManager.create_gatt_server()
        server.add_service(
            0xB2E4,
            [(0xB2E5, BLEManager.FLAG_READ | BLEManager.FLAG_WRITE, 128)],
            owner_tag="ondevice-test",
        )
        handles = server.register()
        self.assertTrue(server.is_registered())
        self.assertEqual(len(handles), 1)
        handle = handles[0][0]
        server.write(handle, b"abc")
        self.assertEqual(bytes(server.read(handle)), b"abc")

        # Power-cycle the controller behind the manager's back: NimBLE drops
        # its GATT table, so the cached handle is stale and register() must heal.
        ble = BLEManager.get_ble()
        ble.active(False)
        ble.active(True)
        handles2 = server.register()
        self.assertTrue(server.is_registered())
        self.assertEqual(len(handles2), 1)
        handle2 = handles2[0][0]
        server.write(handle2, b"xyz")
        self.assertEqual(bytes(server.read(handle2)), b"xyz")


if __name__ == "__main__":
    unittest.main()
