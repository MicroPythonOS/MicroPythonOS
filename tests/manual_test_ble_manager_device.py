"""Manual two-board GATT echo test for BLEManager.

Requires a puppet ESP32-S3 running tests/puppet_ble_echo.py in BLE range.
Not auto-discovered by the test suite (manual_* prefix):
    python3 scripts/test_runner.py tests/manual_test_ble_manager_device.py --ondevice --port /dev/ttyACM0 --timeout 120
"""

import sys
import time
import unittest

from mpos import BLEManager

PUPPET_NAME = b"BLE-Puppet"
ECHO_SVC_UUID = "12345678-1234-1234-1234-123456789ABC"
ECHO_CHAR_UUID = "12345678-1234-1234-1235-123456789ABC"

_TIMEOUT_MS = 15000


class TestBLEManagerManualDevice(unittest.TestCase):
    def setUp(self):
        if sys.platform != "esp32":
            raise unittest.SkipTest("Requires ESP32 hardware with BLE")
        BLEManager.Simulation.reset()
        BLEManager.activate()

    def tearDown(self):
        BLEManager.Simulation.reset()

    def _find_puppet(self, timeout_ms=None):
        if timeout_ms is None:
            timeout_ms = _TIMEOUT_MS
        BLEManager.clear_scan_results()
        BLEManager.clear_scan_filters()
        BLEManager.start_scan(duration_ms=0, interval_us=30000, window_us=30000, active=True)
        deadline = time.ticks_add(time.ticks_ms(), timeout_ms)
        found = None
        while time.ticks_diff(deadline, time.ticks_ms()) > 0 and found is None:
            for result in BLEManager.get_scan_results():
                parsed = BLEManager.ad_parse(result.adv_data)
                name = parsed.get(BLEManager.AD_TYPE_SHORT_NAME)
                if name is None:
                    name = parsed.get(BLEManager.AD_TYPE_COMPLETE_NAME)
                if isinstance(name, list):
                    name = name[0] if name else None
                if name and PUPPET_NAME in name:
                    found = result
                    break
            time.sleep_ms(50)
        BLEManager.stop_scan()
        return found

    def test_gatt_echo_with_puppet(self):
        puppet = self._find_puppet()
        self.assertIsNotNone(puppet, "Puppet 'BLE-Puppet' not found")

        seen = {"notify": None, "error": None}

        client = BLEManager.create_gatt_client(
            target_service_uuid=ECHO_SVC_UUID,
            target_char_uuid=ECHO_CHAR_UUID,
        )
        client.addr_type = puppet.addr_type
        client.addr = puppet.addr
        client.on_error = lambda c, msg: seen.__setitem__("error", msg)
        client.on_notify = lambda c, handle, data: seen.__setitem__("notify", bytes(data))

        def on_char_done(c):
            c.write(c.value_handle, b"ping", response=True)

        client.on_char_done = on_char_done
        client.connect()
        deadline = time.ticks_add(time.ticks_ms(), _TIMEOUT_MS)
        while seen["notify"] is None and seen["error"] is None and time.ticks_diff(deadline, time.ticks_ms()) > 0:
            time.sleep_ms(50)
        if client.is_connected:
            client.disconnect()
        client.close()
        self.assertIsNone(seen["error"], "GATT error: %s" % seen["error"])
        self.assertEqual(seen["notify"], b"ping")


if __name__ == "__main__":
    unittest.main()
