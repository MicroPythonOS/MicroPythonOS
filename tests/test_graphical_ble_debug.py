"""Graphical tests for the BLE Debug app on desktop (BLE simulation)."""

import sys
import unittest

import lvgl as lv
import mpos.ui
from mpos import AppManager, BLEManager, click_button, wait_for_text
from mpos.ui.testing import wait_for_render


class TestGraphicalBLEDebug(unittest.TestCase):
    def setUp(self):
        BLEManager.Simulation.reset()

    def tearDown(self):
        try:
            if mpos.activity_navigator.get_foreground_app() == "com.micropythonos.ble_debug":
                mpos.ui.back_screen()
                wait_for_render(10)
        except Exception:
            pass
        BLEManager.Simulation.reset()

    def _start(self):
        result = AppManager.start_app("com.micropythonos.ble_debug")
        self.assertTrue(result, "Failed to start BLE Debug app")
        self.assertTrue(wait_for_text("BLE Debug", timeout=10), "BLE Debug header missing")
        wait_for_render(20)
        activity = mpos.ui.screen_stack[-1][0]
        self.assertTrue(hasattr(activity, "scan_btn"), "BLE Debug activity not foreground")
        return activity

    @unittest.skipIf(sys.platform == "esp32", "uses BLE simulation")
    def test_starts_in_simulation_with_server(self):
        activity = self._start()
        status = activity.status_label.get_text()
        self.assertIn("Simulation", status)
        self.assertIn("de:ad:be:ef:ca:fe", status)
        self.assertEqual(activity.own_mac_label.get_text(), "MAC: de:ad:be:ef:ca:fe")
        self.assertTrue(activity.panels["Scan"].has_flag(lv.obj.FLAG.HIDDEN) is False)
        self.assertTrue(activity.panels["Adv"].has_flag(lv.obj.FLAG.HIDDEN) is True)
        server = BLEManager.get_gatt_server()
        self.assertIsNotNone(server)
        self.assertTrue(server.is_registered())
        self.assertIsNotNone(activity._server_handle)
        self.assertTrue(activity.server_status_label.get_text().startswith("Registered"))
        log_text = activity.log_label.get_text()
        self.assertIn("active (Simulation)", log_text)
        self.assertIn("GATT server registered", log_text)

    @unittest.skipIf(sys.platform == "esp32", "uses BLE simulation")
    def test_tab_switching_shows_one_panel(self):
        activity = self._start()
        for name in ("Adv", "Server", "Client", "Log", "Scan"):
            self.assertTrue(click_button(name), "Tab '%s' not clickable" % name)
            wait_for_render(10)
            for other, panel in activity.panels.items():
                hidden = bool(panel.has_flag(lv.obj.FLAG.HIDDEN))
                if other == name:
                    self.assertFalse(hidden, "Panel '%s' should be visible" % name)
                else:
                    self.assertTrue(hidden, "Panel '%s' should be hidden on tab '%s'" % (other, name))

    @unittest.skipIf(sys.platform == "esp32", "uses BLE simulation")
    def test_scan_list_detail_and_clear(self):
        activity = self._start()
        self.assertTrue(click_button("Start Scan"))
        wait_for_render(10)
        self.assertTrue(BLEManager.is_scanning())
        self.assertEqual(activity.scan_btn_label.get_text(), "Stop Scan")
        self.assertEqual(activity.scan_count_label.get_text(), "3 devices")
        self.assertEqual(len(activity._scan_rows), 3)
        self.assertIn("scan: aa:bb:cc:dd:ee:01 Simulated Phone -42 dBm", activity.log_label.get_text())

        self.assertTrue(click_button("Simulated Phone"))
        wait_for_render(5)
        info = activity.scan_info_label.get_text()
        self.assertIn("Simulated Phone", info)
        self.assertIn("aa:bb:cc:dd:ee:01", info)
        self.assertIn("Name: Simulated Phone", info)
        self.assertEqual(activity.client_addr_input.get_text(), "aa:bb:cc:dd:ee:01")

        # A repeated advertisement updates RSSI without adding a row.
        adv = BLEManager.ad_build([(BLEManager.AD_TYPE_COMPLETE_NAME, b"Simulated Phone")])
        BLEManager.Simulation.inject_scan_result("aa:bb:cc:dd:ee:01", -20, adv)
        wait_for_render(5)
        self.assertEqual(activity.scan_count_label.get_text(), "3 devices")
        self.assertIn("-20 dBm", activity._scan_rows["aa:bb:cc:dd:ee:01"]["label"].get_text())

        self.assertTrue(click_button("Stop Scan"))
        wait_for_render(5)
        self.assertFalse(BLEManager.is_scanning())
        self.assertEqual(activity.scan_btn_label.get_text(), "Start Scan")

        self.assertTrue(click_button("Clear Scan"))
        wait_for_render(5)
        self.assertEqual(activity.scan_count_label.get_text(), "0 devices")
        self.assertEqual(len(activity._scan_rows), 0)
        self.assertEqual(len(BLEManager.get_scan_results()), 0)
        self.assertEqual(activity.scan_info_label.get_text(), "Tap a device to inspect")

    @unittest.skipIf(sys.platform == "esp32", "uses BLE simulation")
    def test_advertise_toggle_and_payload(self):
        activity = self._start()
        self.assertTrue(click_button("Adv"))
        wait_for_render(5)
        activity.adv_name_input.set_text("BLE-Unit")
        self.assertTrue(click_button("Start Advertising"))
        wait_for_render(5)
        self.assertTrue(BLEManager.is_advertising())
        self.assertEqual(activity.adv_status_label.get_text(), "Advertising")
        self.assertEqual(activity.adv_btn_label.get_text(), "Stop Advertising")
        ble = BLEManager.get_ble()
        self.assertIn("Payload: ", activity.adv_hex_label.get_text())
        parsed = BLEManager.ad_parse(ble._adv_data)
        self.assertEqual(parsed[BLEManager.AD_TYPE_SHORT_NAME], b"BLE-Unit")
        self.assertEqual(
            parsed[BLEManager.AD_TYPE_SERVICE_UUID_16_COMPLETE],
            b"\xe4\xb2",
        )
        self.assertTrue(ble._adv_connectable)

        self.assertTrue(click_button("Stop Advertising"))
        wait_for_render(5)
        self.assertFalse(BLEManager.is_advertising())
        self.assertEqual(activity.adv_status_label.get_text(), "Stopped")
        self.assertEqual(activity.adv_btn_label.get_text(), "Start Advertising")

        # A name that would not fit in 31 bytes is rejected, not truncated silently.
        activity.adv_name_input.set_text("A" * 30)
        self.assertTrue(click_button("Start Advertising"))
        wait_for_render(5)
        self.assertFalse(BLEManager.is_advertising())
        self.assertTrue(activity.adv_status_label.get_text().startswith("Error:"))

    @unittest.skipIf(sys.platform == "esp32", "uses BLE simulation")
    def test_gatt_server_write_read_echo_notify(self):
        activity = self._start()
        self.assertTrue(click_button("Server"))
        wait_for_render(5)
        handle = activity._server_handle
        self.assertIsNotNone(handle)
        self.assertIn("Registered, handle %d" % handle, activity.server_status_label.get_text())

        BLEManager.Simulation.inject_central_connect(9, b"\x01\x02\x03\x04\x05\x06")
        wait_for_render(5)
        self.assertEqual(activity.server_centrals_label.get_text(), "Centrals: 1")
        self.assertIn("central connect 9 01:02:03:04:05:06", activity.log_label.get_text())

        BLEManager.Simulation.inject_gatt_write(9, handle, b"abc")
        wait_for_render(5)
        self.assertIn("Last write [9]", activity.server_last_write_label.get_text())
        self.assertIn("'abc'", activity.server_last_write_label.get_text())
        self.assertIn("server write [9]", activity.log_label.get_text())
        server = BLEManager.get_gatt_server()
        self.assertEqual(bytes(server.read(handle)), b"abc")

        result = BLEManager._internal_irq(BLEManager.IRQ_GATTS_READ_REQUEST, (9, handle))
        self.assertEqual(result, 0)
        self.assertEqual(bytes(server.read(handle)), b"abc")

        self.assertTrue(click_button("Echo: Off"))
        wait_for_render(5)
        self.assertEqual(activity.echo_btn_label.get_text(), "Echo: On")
        BLEManager.Simulation.inject_gatt_write(9, handle, b"echo")
        wait_for_render(5)
        mock_ble = BLEManager.get_ble()
        self.assertEqual(mock_ble._notify_data, b"echo")

        self.assertTrue(click_button("Notify"))
        wait_for_render(5)
        self.assertEqual(mock_ble._notify_data, b"echo")
        self.assertIn("notified 1 central(s)", activity.log_label.get_text())

        self.assertTrue(click_button("Reset value"))
        wait_for_render(5)
        self.assertIn("(reset)", activity.server_last_write_label.get_text())
        self.assertEqual(bytes(server.read(handle)), b"ble-debug-ready")

        BLEManager.Simulation.inject_central_disconnect(9)
        wait_for_render(5)
        self.assertEqual(activity.server_centrals_label.get_text(), "Centrals: 0")
        self.assertTrue(click_button("Notify"))
        wait_for_render(5)
        self.assertIn("no central connected", activity.log_label.get_text())

    @unittest.skipIf(sys.platform == "esp32", "uses BLE simulation")
    def test_gatt_client_connect_read_write_notify_and_errors(self):
        activity = self._start()
        self.assertTrue(click_button("Client"))
        wait_for_render(5)
        self.assertEqual(activity.client_addr_input.get_text(), "aa:bb:cc:dd:ee:01")
        self.assertEqual(activity.client_service_input.get_text(), "B2E4")
        self.assertEqual(activity.client_char_input.get_text(), "B2E5")

        self.assertTrue(click_button("Connect"))
        wait_for_render(10)
        client = activity._client
        self.assertIsNotNone(client)
        self.assertTrue(client.is_connected)
        self.assertEqual(client.value_handle, 10)
        self.assertEqual(activity.client_connect_btn_label.get_text(), "Disconnect")
        self.assertEqual(activity.client_status_label.get_text(), "Char handle 10")
        self.assertIn("client connected", activity.log_label.get_text())
        self.assertIn("services done: 1", activity.log_label.get_text())

        activity.client_value_input.set_text("ping")
        self.assertTrue(click_button("Write"))
        wait_for_render(10)
        self.assertEqual(activity.client_status_label.get_text(), "Write ok")
        self.assertEqual(BLEManager.get_ble()._gatt_buffer, b"ping")

        self.assertTrue(click_button("Read"))
        wait_for_render(10)
        self.assertIn("Read:", activity.client_status_label.get_text())
        self.assertIn("'ping'", activity.client_status_label.get_text())

        conn_handle = client._conn_handle
        BLEManager.Simulation.inject_gatt_notify(conn_handle, 10, b"hey")
        wait_for_render(5)
        self.assertEqual(activity.client_status_label.get_text(), "Notify: 68 65 79 'hey'")
        self.assertIn("notify [10]", activity.log_label.get_text())

        self.assertTrue(click_button("Disconnect"))
        wait_for_render(5)
        self.assertIsNone(activity._client)
        self.assertEqual(activity.client_connect_btn_label.get_text(), "Connect")
        self.assertEqual(activity.client_status_label.get_text(), "Disconnected")

        activity.client_addr_input.set_text("not-a-mac")
        self.assertTrue(click_button("Connect"))
        wait_for_render(5)
        self.assertIsNone(activity._client)
        self.assertEqual(activity.client_status_label.get_text(), "Invalid address")

        activity.client_addr_input.set_text("aa:bb:cc:dd:ee:01")
        activity.client_service_input.set_text("9999")
        BLEManager.get_ble().gattc_services = [(1, 5, 0x8888)]
        self.assertTrue(click_button("Connect"))
        wait_for_render(10)
        self.assertIsNone(activity._client)
        self.assertEqual(activity.client_connect_btn_label.get_text(), "Connect")
        self.assertIn("service not found", activity.client_status_label.get_text())
        self.assertIn("client error: service not found", activity.log_label.get_text())

    @unittest.skipIf(sys.platform == "esp32", "uses BLE simulation")
    def test_log_tab_and_remote_disconnect(self):
        activity = self._start()
        self.assertTrue(click_button("Client"))
        wait_for_render(5)
        self.assertTrue(click_button("Connect"))
        wait_for_render(10)
        client = activity._client
        self.assertIsNotNone(client)
        conn_handle = client._conn_handle
        BLEManager.get_ble().gap_disconnect(conn_handle)
        wait_for_render(10)
        self.assertIsNone(activity._client)
        self.assertEqual(activity.client_connect_btn_label.get_text(), "Connect")
        self.assertEqual(activity.client_status_label.get_text(), "Disconnected")

        self.assertTrue(click_button("Log"))
        wait_for_render(5)
        self.assertTrue(activity.log_label.get_text() != "")
        self.assertTrue(click_button("Clear Log"))
        wait_for_render(5)
        self.assertEqual(activity.log_label.get_text(), "")
        BLEManager.Simulation.inject_central_connect(5, b"\x01\x02\x03\x04\x05\x06")
        wait_for_render(5)
        self.assertIn("central connect 5", activity.log_label.get_text())

    @unittest.skipIf(sys.platform == "esp32", "uses BLE simulation")
    def test_server_handle_with_other_service_and_owner_cleanup(self):
        server = BLEManager.create_gatt_server()
        server.add_service(0xAAA0, [(0xAAA1, BLEManager.FLAG_WRITE)], owner_tag="other")
        other_handle = 10
        activity = self._start()
        self.assertIsNotNone(activity._server_handle)
        self.assertNotEqual(activity._server_handle, other_handle)
        other_handle = other_handle if other_handle != activity._server_handle else 11
        self.assertEqual(activity.server_status_label.get_text(), "Registered, handle %d" % activity._server_handle)

        BLEManager.Simulation.inject_central_connect(9, b"\x01\x02\x03\x04\x05\x06")
        BLEManager.Simulation.inject_gatt_write(9, other_handle, b"other")
        wait_for_render(5)
        self.assertEqual(activity.server_last_write_label.get_text(), "Last write: -")
        BLEManager.Simulation.inject_gatt_write(9, activity._server_handle, b"mine")
        wait_for_render(5)
        self.assertIn("'mine'", activity.server_last_write_label.get_text())

        mpos.ui.back_screen()
        wait_for_render(20)
        owners = [defn[4] for defn in server._service_defs]
        self.assertFalse("com.micropythonos.ble_debug" in owners)
        self.assertTrue("other" in owners)

    @unittest.skipIf(sys.platform == "esp32", "uses BLE simulation")
    def test_scan_addr_type_kept_and_name_preserved(self):
        activity = self._start()
        adv = BLEManager.ad_build([(BLEManager.AD_TYPE_COMPLETE_NAME, b"RandomPeer")])
        BLEManager.Simulation.inject_scan_result(
            b"\xaa\xbb\xcc\xdd\xee\x21", -40, adv, addr_type=1
        )
        wait_for_render(5)
        self.assertTrue(click_button("RandomPeer"))
        wait_for_render(5)
        self.assertTrue(click_button("Client"))
        wait_for_render(5)
        self.assertTrue(click_button("Connect"))
        wait_for_render(10)
        self.assertIsNotNone(activity._client)
        self.assertEqual(activity._client.addr_type, 1)
        self.assertEqual(BLEManager.get_ble().last_connect_timeout, 10000)
        self.assertTrue(click_button("Disconnect"))
        wait_for_render(5)

        # A scan response without a name must not wipe the discovered name.
        adv_no_name = BLEManager.ad_build([(BLEManager.AD_TYPE_FLAGS, b"\x06")])
        BLEManager.Simulation.inject_scan_result(
            b"\xaa\xbb\xcc\xdd\xee\x21", -30, adv_no_name, addr_type=1
        )
        wait_for_render(5)
        row_text = activity._scan_rows["aa:bb:cc:dd:ee:21"]["label"].get_text()
        self.assertIn("RandomPeer", row_text)
        self.assertIn("-30 dBm", row_text)

    @unittest.skipIf(sys.platform == "esp32", "uses BLE simulation")
    def test_busy_owner_prevents_takeover_and_survives_pause(self):
        self.assertTrue(BLEManager.acquire("other"))
        activity = self._start()
        self.assertIn("Bluetooth in use", activity.status_label.get_text())
        self.assertFalse(activity._ble_started)
        self.assertIn("other", BLEManager._owners)
        self.assertTrue(BLEManager.is_active())
        mpos.ui.back_screen()
        wait_for_render(20)
        self.assertIn("other", BLEManager._owners)
        self.assertTrue(BLEManager.is_active())

    @unittest.skipIf(sys.platform == "esp32", "uses BLE simulation")
    def test_registered_gatt_table_is_not_power_cycled(self):
        BLEManager.activate()
        server = BLEManager.create_gatt_server()
        server.add_service(0xAAA0, [(0xAAA1, BLEManager.FLAG_WRITE)], owner_tag="other")
        server.register()
        ble = BLEManager.get_ble()
        activity = self._start()
        self.assertEqual(activity.server_status_label.get_text(), "Server in use")
        self.assertTrue(server.is_registered())
        self.assertIsNone(activity._server_handle)
        self.assertEqual(ble.register_calls, 1)

    @unittest.skipIf(sys.platform == "esp32", "uses BLE simulation")
    def test_leaving_app_deactivates_ble(self):
        activity = self._start()
        self.assertTrue(BLEManager.is_active())
        self.assertTrue(click_button("Client"))
        wait_for_render(5)
        self.assertTrue(click_button("Connect"))
        wait_for_render(10)
        self.assertIsNotNone(activity._client)
        activity._ble_stop()
        wait_for_render(10)
        self.assertFalse(BLEManager.is_active())
        self.assertEqual(BLEManager._owners, set())
        self.assertFalse(BLEManager.is_advertising())
        self.assertFalse(BLEManager.is_scanning())
        self.assertEqual(BLEManager._irq_handlers, [])
        self.assertIsNone(activity._client)
        self.assertEqual(activity.client_connect_btn_label.get_text(), "Connect")
        self.assertEqual(activity.client_status_label.get_text(), "Idle")
        mpos.ui.back_screen()
        wait_for_render(20)
        self.assertNotEqual(mpos.activity_navigator.get_foreground_app(), "com.micropythonos.ble_debug")


if __name__ == "__main__":
    unittest.main()
