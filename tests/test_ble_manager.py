"""Unit tests for BLEManager, GattServer and GattClient (desktop, using MockBLE)."""

import sys
import time
import unittest

from mpos import BLEManager, GattClient, GattServer, ScanResult


class BLEBase(unittest.TestCase):
    def setUp(self):
        if sys.platform == "esp32":
            raise unittest.SkipTest("uses BLE simulation")
        BLEManager.Simulation.reset()

    def tearDown(self):
        BLEManager.Simulation.reset()

    def _activate_and_mask(self):
        BLEManager.activate()
        BLEManager.register_irq(lambda event, data: None)


class TestLifecycle(BLEBase):
    def test_is_available_desktop(self):
        self.assertFalse(BLEManager.is_available())

    def test_get_ble_and_simulation(self):
        self.assertIsNotNone(BLEManager.get_ble())
        self.assertTrue(BLEManager.is_simulation())

    def test_activate_deactivate(self):
        BLEManager.activate()
        self.assertTrue(BLEManager.is_active())
        BLEManager.deactivate()
        self.assertFalse(BLEManager.is_active())

    def test_acquire_release_exclusive_ownership(self):
        self.assertTrue(BLEManager.acquire("owner-a"))
        self.assertTrue(BLEManager.is_active())
        self.assertTrue(BLEManager.acquire("owner-a"))
        self.assertFalse(BLEManager.acquire("owner-b"))
        self.assertFalse(BLEManager.release("owner-b"))
        self.assertTrue(BLEManager.is_active())
        self.assertTrue(BLEManager.release("owner-a"))
        self.assertFalse(BLEManager.is_active())
        self.assertFalse(BLEManager.release("owner-a"))
        raised = False
        try:
            BLEManager.acquire(None)
        except ValueError:
            raised = True
        self.assertTrue(raised)
        self.assertFalse(BLEManager.is_active())

    def test_deactivate_from_irq_is_rejected(self):
        BLEManager.activate()
        errors = []

        def handler(event, data):
            try:
                BLEManager.deactivate()
            except RuntimeError as e:
                errors.append(str(e))

        BLEManager.register_irq(handler)
        BLEManager._internal_irq(BLEManager.IRQ_SCAN_DONE, None)
        self.assertEqual(len(errors), 1)
        self.assertTrue(BLEManager.is_active())

    def test_release_last_owner_from_irq_is_rejected(self):
        self.assertTrue(BLEManager.acquire("owner-a"))
        errors = []

        def handler(event, data):
            try:
                BLEManager.release("owner-a")
            except RuntimeError as e:
                errors.append(str(e))

        BLEManager.register_irq(handler)
        BLEManager._internal_irq(BLEManager.IRQ_SCAN_DONE, None)
        self.assertEqual(len(errors), 1)
        self.assertIn("owner-a", BLEManager._owners)
        self.assertTrue(BLEManager.is_active())

    def test_activate_failure_leaves_clean_state(self):
        ble = BLEManager.get_ble()

        def fail_active(state=None):
            raise OSError(12)

        ble.active = fail_active
        raised = False
        try:
            BLEManager.activate()
        except OSError:
            raised = True
        self.assertTrue(raised)
        self.assertFalse(BLEManager.is_advertising())
        self.assertFalse(BLEManager._scanning)


class TestADUtilities(BLEBase):
    def test_ad_field(self):
        field = BLEManager.ad_field(0x09, b"Hello")
        self.assertEqual(field[0], 6)
        self.assertEqual(field[1], 0x09)
        self.assertEqual(field[2:], b"Hello")

    def test_ad_parse_empty(self):
        self.assertEqual(BLEManager.ad_parse(b""), {})

    def test_ad_parse_name(self):
        adv = bytes([5, 0x09]) + b"Test"
        parsed = BLEManager.ad_parse(adv)
        self.assertEqual(parsed[0x09], b"Test")

    def test_ad_parse_multiple_and_repeated(self):
        adv = bytes([5, 0x09]) + b"Test" + bytes([3, 0x03, 0x34, 0x12])
        parsed = BLEManager.ad_parse(adv)
        self.assertEqual(parsed[0x09], b"Test")
        self.assertEqual(parsed[0x03], b"\x34\x12")
        repeated = bytes([3, 0x09, 0x41, 0x42]) + bytes([3, 0x09, 0x43, 0x44])
        parsed = BLEManager.ad_parse(repeated)
        self.assertTrue(isinstance(parsed[0x09], list))
        self.assertEqual(parsed[0x09][0], b"AB")
        self.assertEqual(parsed[0x09][1], b"CD")

    def test_ad_parse_truncated_stops(self):
        parsed = BLEManager.ad_parse(bytes([10, 0x09, 0x41]))
        self.assertEqual(parsed, {})

    def test_ad_build_and_overflow(self):
        fields = [(0x09, b"Hi"), (0x03, b"\x34\x12")]
        result = BLEManager.ad_build(fields)
        parsed = BLEManager.ad_parse(result)
        self.assertEqual(parsed[0x09], b"Hi")
        self.assertEqual(parsed[0x03], b"\x34\x12")
        raised = False
        try:
            BLEManager.ad_build([(0x09, b"A" * 30)])
        except ValueError:
            raised = True
        self.assertTrue(raised)
        # Pre-framed field bytes are accepted too
        preframed = BLEManager.ad_field(0x09, b"X")
        self.assertEqual(BLEManager.ad_build([preframed]), preframed)

    def test_ad_name_helpers(self):
        ad_type, data = BLEManager.ad_name("Test", short=False)
        self.assertEqual(ad_type, BLEManager.AD_TYPE_COMPLETE_NAME)
        self.assertEqual(data, b"Test")
        ad_type, data = BLEManager.ad_name("Test", short=True)
        self.assertEqual(ad_type, BLEManager.AD_TYPE_SHORT_NAME)
        ad_type, data = BLEManager.ad_name("A" * 40)
        self.assertEqual(len(data), 29)
        self.assertEqual(ad_type, BLEManager.AD_TYPE_SHORT_NAME)
        ad_type, data = BLEManager.ad_name("A" * 29)
        self.assertEqual(ad_type, BLEManager.AD_TYPE_COMPLETE_NAME)
        self.assertEqual(len(data), 29)
        ad_type, data = BLEManager.ad_name("\u00e9" * 15)
        self.assertEqual(ad_type, BLEManager.AD_TYPE_SHORT_NAME)
        self.assertEqual(len(data), 28)
        self.assertEqual(data.decode("utf-8"), "\u00e9" * 14)

    def test_ad_service_uuid_and_data(self):
        ad_type, data = BLEManager.ad_service_uuid(0xB1E3)
        self.assertEqual(ad_type, BLEManager.AD_TYPE_SERVICE_UUID_16_COMPLETE)
        self.assertEqual(data, b"\xe3\xb1")
        ad_type, data = BLEManager.ad_service_uuid(0xB1E3, complete=False)
        self.assertEqual(ad_type, BLEManager.AD_TYPE_SERVICE_UUID_16_INCOMPLETE)
        ad_type, data = BLEManager.ad_service_uuid("6E400001-B5A3-F393-E0A9-E50E24DCCA9E")
        self.assertEqual(ad_type, BLEManager.AD_TYPE_SERVICE_UUID_128_COMPLETE)
        self.assertEqual(len(data), 16)
        self.assertEqual(data[0], 0x9E)
        ad_type, data = BLEManager.ad_service_data(0xB1E3, b"\x05")
        self.assertEqual(ad_type, BLEManager.AD_TYPE_SERVICE_DATA_16)
        self.assertEqual(data, b"\xe3\xb1\x05")
        ad_type, data = BLEManager.ad_service_data("6E400001-B5A3-F393-E0A9-E50E24DCCA9E", b"\x01")
        self.assertEqual(ad_type, BLEManager.AD_TYPE_SERVICE_DATA_128)
        self.assertEqual(len(data), 17)

    def test_ad_manufacturer(self):
        ad_type, data = BLEManager.ad_manufacturer(0x1234, b"\xaa")
        self.assertEqual(ad_type, 0xFF)
        self.assertEqual(data, b"\x34\x12\xaa")


class TestMACAndUUID(BLEBase):
    def test_mac_helpers(self):
        addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        self.assertEqual(BLEManager.mac_str(addr), "aa:bb:cc:dd:ee:ff")
        self.assertEqual(BLEManager.mac_bytes("aa:bb:cc:dd:ee:ff"), addr)
        self.assertTrue(BLEManager.mac_compare(addr, "aa:bb:cc:dd:ee:ff"))
        self.assertFalse(BLEManager.mac_compare(addr, "aa:bb:cc:dd:ee:00"))
        for bad in ("aa:bb", "zz:bb:cc:dd:ee:ff", b"\x01\x02"):
            raised = False
            try:
                BLEManager.mac_bytes(bad)
            except ValueError:
                raised = True
            self.assertTrue(raised)

    def test_uuid_eq_normalizes(self):
        self.assertTrue(BLEManager.uuid_eq(0xB2E4, 0xB2E4))
        self.assertTrue(BLEManager.uuid_eq(0xB2E4, b"\xe4\xb2"))
        self.assertTrue(BLEManager.uuid_eq(b"\xe4\xb2", 0xB2E4))
        self.assertTrue(BLEManager.uuid_eq(0xB2E4, "B2E4"))
        self.assertTrue(BLEManager.uuid_eq("0xB2E4", b"\xe4\xb2"))
        self.assertFalse(BLEManager.uuid_eq(0xB2E4, 0xB2E5))
        uuid128 = "6E400001-B5A3-F393-E0A9-E50E24DCCA9E"
        raw128 = bytes(b"\x9e\xca\xdc\x24\x0e\xe5\xa9\xe0\x93\xf3\xa3\xb5\x01\x00\x40\x6e")
        self.assertTrue(BLEManager.uuid_eq(uuid128, raw128))
        self.assertEqual(BLEManager.uuid_bytes(uuid128), raw128)

    def test_uuid_32bit_normalized_for_gatt(self):
        raw_base = BLEManager.uuid_bytes("12345678-0000-1000-8000-00805F9B34FB")
        self.assertTrue(BLEManager.uuid_eq(0x12345678, raw_base))
        self.assertTrue(BLEManager.uuid_eq(b"\x78\x56\x34\x12", raw_base))
        self.assertEqual(BLEManager.uuid(0x12345678), raw_base)
        self.assertFalse(
            BLEManager.uuid_eq(0x12345678, "12345679-0000-1000-8000-00805F9B34FB")
        )

    def test_uuid_bytes_rejects_invalid(self):
        self.assertIsNone(BLEManager.uuid_bytes(-1))
        self.assertIsNone(BLEManager.uuid_bytes("not-a-uuid"))
        self.assertIsNone(BLEManager.uuid_bytes(b"\x01\x02\x03"))


class TestScanning(BLEBase):
    def setUp(self):
        super().setUp()
        self._activate_and_mask()

    def test_scan_produces_parsed_results(self):
        BLEManager.start_scan(duration_ms=1000)
        results = BLEManager.get_scan_results()
        self.assertTrue(len(results) > 0)
        self.assertTrue(isinstance(results[0], ScanResult))
        self.assertTrue(isinstance(results[0].parsed_ad, dict))
        self.assertFalse(BLEManager.is_scanning())

    def test_scan_deduplicates_by_address(self):
        BLEManager.clear_scan_results()
        BLEManager.Simulation.inject_scan_result("aa:bb:cc:dd:ee:01", -40, bytes([5, 0x09]) + b"First")
        BLEManager.Simulation.inject_scan_result("aa:bb:cc:dd:ee:01", -30, bytes([5, 0x09]) + b"First")
        results = BLEManager.get_scan_results()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].rssi, -30)

    def test_scan_results_capped(self):
        BLEManager.clear_scan_results()
        for i in range(70):
            addr = bytes([0xAA, 0xBB, 0xCC, 0xDD, 0xEE, i])
            BLEManager.Simulation.inject_scan_result(addr, -50, bytes([5, 0x09]) + b"Dev")
        results = BLEManager.get_scan_results()
        self.assertEqual(len(results), 64)
        self.assertEqual(results[0].addr[5], 6)
        self.assertEqual(results[63].addr[5], 69)

    def test_scan_filter_by_name_str_and_bytes(self):
        BLEManager.clear_scan_results()
        BLEManager.add_scan_filter(name="Phone")
        BLEManager.start_scan(duration_ms=1000)
        results = BLEManager.get_scan_results()
        self.assertEqual(len(results), 1)
        self.assertIn(b"Phone", results[0].parsed_ad.get(9))
        BLEManager.clear_scan_filters()
        BLEManager.clear_scan_results()
        BLEManager.add_scan_filter(name=b"Watch")
        BLEManager.start_scan(duration_ms=1000)
        results = BLEManager.get_scan_results()
        self.assertEqual(len(results), 1)
        self.assertIn(b"Watch", results[0].parsed_ad.get(9))

    def test_scan_filter_no_match(self):
        BLEManager.clear_scan_results()
        BLEManager.add_scan_filter(name="ZzZzNoMatch")
        BLEManager.start_scan(duration_ms=1000)
        self.assertEqual(len(BLEManager.get_scan_results()), 0)

    def test_scan_filter_by_mac_and_service_uuid_and_manufacturer(self):
        adv = BLEManager.ad_build([
            (BLEManager.AD_TYPE_COMPLETE_NAME, b"Beacon"),
            BLEManager.ad_service_uuid(0xB1E3),
            BLEManager.ad_manufacturer(0x004C, b"\x02\x15"),
        ])
        BLEManager.clear_scan_results()
        BLEManager.clear_scan_filters()
        BLEManager.add_scan_filter(mac="aa:bb:cc:dd:ee:09")
        BLEManager.Simulation.inject_scan_result("aa:bb:cc:dd:ee:09", -45, adv)
        self.assertEqual(len(BLEManager.get_scan_results()), 1)
        BLEManager.clear_scan_results()
        BLEManager.clear_scan_filters()
        BLEManager.add_scan_filter(service_uuid=0xB1E3)
        BLEManager.Simulation.inject_scan_result("aa:bb:cc:dd:ee:09", -45, adv)
        self.assertEqual(len(BLEManager.get_scan_results()), 1)
        BLEManager.clear_scan_results()
        BLEManager.clear_scan_filters()
        BLEManager.add_scan_filter(manufacturer_id=0x004C)
        BLEManager.Simulation.inject_scan_result("aa:bb:cc:dd:ee:09", -45, adv)
        self.assertEqual(len(BLEManager.get_scan_results()), 1)
        BLEManager.clear_scan_results()
        BLEManager.clear_scan_filters()
        BLEManager.add_scan_filter(manufacturer_id=0x9999)
        BLEManager.Simulation.inject_scan_result("aa:bb:cc:dd:ee:09", -45, adv)
        self.assertEqual(len(BLEManager.get_scan_results()), 0)

    def test_scan_filter_repeated_ad_fields_no_crash(self):
        BLEManager.clear_scan_results()
        adv = BLEManager.ad_build([
            (BLEManager.AD_TYPE_SHORT_NAME, b"A"),
            (BLEManager.AD_TYPE_SHORT_NAME, b"B"),
        ])
        BLEManager.clear_scan_filters()
        BLEManager.add_scan_filter(name="A")
        BLEManager.Simulation.inject_scan_result("aa:bb:cc:dd:ee:10", -50, adv)
        self.assertEqual(len(BLEManager.get_scan_results()), 1)
        BLEManager.clear_scan_results()
        BLEManager.clear_scan_filters()
        BLEManager.add_scan_filter(name="B")
        BLEManager.Simulation.inject_scan_result("aa:bb:cc:dd:ee:10", -50, adv)
        self.assertEqual(len(BLEManager.get_scan_results()), 1)

    def test_scan_filter_uuid_width_does_not_false_match(self):
        # A 16-bit filter must not match a 128-bit UUID that happens to
        # contain the same two bytes at an even offset.
        adv128 = BLEManager.ad_build([
            BLEManager.ad_service_uuid("6E400001-B5A3-F393-E0A9-E50E24DCCA9E"),
        ])
        BLEManager.clear_scan_filters()
        BLEManager.add_scan_filter(service_uuid=0x0001)
        BLEManager.Simulation.inject_scan_result("aa:bb:cc:dd:ee:11", -50, adv128)
        self.assertEqual(len(BLEManager.get_scan_results()), 0)
        BLEManager.clear_scan_results()
        BLEManager.clear_scan_filters()
        BLEManager.add_scan_filter(service_uuid="6E400001-B5A3-F393-E0A9-E50E24DCCA9E")
        BLEManager.Simulation.inject_scan_result("aa:bb:cc:dd:ee:11", -50, adv128)
        self.assertEqual(len(BLEManager.get_scan_results()), 1)

    def test_scan_combines_advertisement_and_scan_response(self):
        BLEManager.clear_scan_results()
        BLEManager.clear_scan_filters()
        BLEManager.add_scan_filter(name="SplitName")
        adv = BLEManager.ad_build([
            (BLEManager.AD_TYPE_FLAGS, b"\x06"),
            BLEManager.ad_service_uuid(0xB1E3),
        ])
        resp = BLEManager.ad_build([
            (BLEManager.AD_TYPE_COMPLETE_NAME, b"SplitName"),
            BLEManager.ad_manufacturer(0x1234, b"\x01"),
        ])
        addr = "aa:bb:cc:dd:ee:30"
        BLEManager.Simulation.inject_scan_result(addr, -40, adv, adv_type=2)
        self.assertEqual(len(BLEManager.get_scan_results()), 0)
        BLEManager.Simulation.inject_scan_result(addr, -42, resp, adv_type=4)
        results = BLEManager.get_scan_results()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].rssi, -42)
        self.assertEqual(results[0].adv_data, adv + resp)
        self.assertEqual(results[0].parsed_ad.get(0x09), b"SplitName")
        self.assertEqual(results[0].parsed_ad.get(0xFF), b"\x34\x12\x01")
        adv2 = BLEManager.ad_build([(BLEManager.AD_TYPE_FLAGS, b"\x06")])
        BLEManager.Simulation.inject_scan_result(addr, -43, adv2, adv_type=2)
        results = BLEManager.get_scan_results()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].rssi, -43)
        self.assertEqual(results[0].adv_data, adv2 + resp)
        self.assertEqual(results[0].parsed_ad.get(0x09), b"SplitName")

    def test_scan_response_state_is_per_address(self):
        BLEManager.clear_scan_results()
        BLEManager.clear_scan_filters()
        adv1 = BLEManager.ad_build([(BLEManager.AD_TYPE_FLAGS, b"\x06")])
        resp1 = BLEManager.ad_build([(BLEManager.AD_TYPE_COMPLETE_NAME, b"PeerOne")])
        adv2 = BLEManager.ad_build([(BLEManager.AD_TYPE_FLAGS, b"\x06")])
        BLEManager.Simulation.inject_scan_result("aa:bb:cc:dd:ee:31", -40, adv1, adv_type=0)
        BLEManager.Simulation.inject_scan_result("aa:bb:cc:dd:ee:31", -41, resp1, adv_type=4)
        BLEManager.Simulation.inject_scan_result("aa:bb:cc:dd:ee:32", -50, adv2, adv_type=0)
        by_addr = {BLEManager.mac_str(r.addr): r for r in BLEManager.get_scan_results()}
        self.assertEqual(by_addr["aa:bb:cc:dd:ee:31"].parsed_ad.get(0x09), b"PeerOne")
        self.assertFalse(0x09 in by_addr["aa:bb:cc:dd:ee:32"].parsed_ad)

    def test_filtered_results_do_not_reach_irq_handler(self):
        received = []
        BLEManager.register_irq(lambda event, data: received.append((event, data)))
        BLEManager.clear_scan_results()
        BLEManager.add_scan_filter(name="NoMatchAtAll")
        BLEManager.start_scan(duration_ms=1000)
        scan_events = [e for e, _ in received if e == BLEManager.IRQ_SCAN_RESULT]
        self.assertEqual(len(scan_events), 0)

    def test_scan_continuous_stays_scanning_until_stop(self):
        BLEManager.start_scan(duration_ms=0)
        self.assertTrue(BLEManager.is_scanning())
        BLEManager.stop_scan()
        self.assertFalse(BLEManager.is_scanning())

    def test_scan_state_restored_when_gap_scan_fails(self):
        ble = BLEManager.get_ble()
        BLEManager.start_scan(duration_ms=0)
        original = BLEManager._scan_config

        def fail_gap_scan(*args):
            raise OSError(11)  # EALREADY on an active scan

        ble.gap_scan = fail_gap_scan
        raised = False
        try:
            BLEManager.start_scan(duration_ms=500)
        except OSError:
            raised = True
        self.assertTrue(raised)
        self.assertTrue(BLEManager.is_scanning())
        self.assertIs(BLEManager._scan_config, original)


class TestAdvertising(BLEBase):
    def setUp(self):
        super().setUp()
        self._activate_and_mask()

    def test_start_stop_advertising(self):
        self.assertFalse(BLEManager.is_advertising())
        BLEManager.start_advertising(name="Test", connectable=True)
        self.assertTrue(BLEManager.is_advertising())
        ble = BLEManager.get_ble()
        self.assertTrue(ble._adv_connectable)
        parsed = BLEManager.ad_parse(ble._adv_data)
        self.assertEqual(parsed.get(9), b"Test")
        BLEManager.stop_advertising()
        self.assertFalse(BLEManager.is_advertising())

    def test_auto_readvertise_preserves_payload(self):
        adv = BLEManager.ad_build([BLEManager.ad_service_uuid(0xB1E3), (0x08, b"Nick")])
        resp = BLEManager.ad_build([(0x09, b"FullName")])
        BLEManager.start_advertising(interval_us=50000, connectable=True, adv_data=adv, resp_data=resp)
        ble = BLEManager.get_ble()
        calls_before = ble.advertise_starts
        BLEManager.Simulation.inject_central_connect(1, b"\x01\x02\x03\x04\x05\x06")
        BLEManager.Simulation.inject_central_disconnect(1)
        self.assertTrue(BLEManager.is_advertising())
        self.assertEqual(ble.advertise_starts, calls_before + 1)
        self.assertEqual(ble._adv_data, adv)
        self.assertEqual(ble._resp_data, resp)
        self.assertEqual(ble._adv_interval, 50000)
        self.assertTrue(ble._adv_connectable)

    def test_auto_readvertise_disabled(self):
        BLEManager.start_advertising(name="Test", connectable=True, auto_restart=False)
        ble = BLEManager.get_ble()
        calls_before = ble.advertise_starts
        BLEManager.Simulation.inject_central_connect(1, b"\x01\x02\x03\x04\x05\x06")
        self.assertFalse(BLEManager.is_advertising())
        BLEManager.Simulation.inject_central_disconnect(1)
        self.assertEqual(ble.advertise_starts, calls_before)
        self.assertFalse(BLEManager.is_advertising())

    def test_handler_can_stop_advertising_on_disconnect(self):
        BLEManager.start_advertising(name="Test", connectable=True)
        ble = BLEManager.get_ble()

        def handler(event, data):
            if event == BLEManager.IRQ_CENTRAL_DISCONNECT:
                BLEManager.stop_advertising()

        BLEManager.register_irq(handler)
        starts_before = ble.advertise_starts
        BLEManager.Simulation.inject_central_connect(1, b"\x01\x02\x03\x04\x05\x06")
        BLEManager.Simulation.inject_central_disconnect(1)
        self.assertFalse(BLEManager.is_advertising())
        self.assertEqual(ble.advertise_starts, starts_before)


class TestSuspendResume(BLEBase):
    def setUp(self):
        super().setUp()
        self._activate_and_mask()

    def test_suspend_resume_restores_adv_and_filters(self):
        adv = BLEManager.ad_build([(0x08, b"Nick")])
        BLEManager.start_advertising(interval_us=70000, connectable=False, adv_data=adv)
        BLEManager.add_scan_filter(name="KeepMe")
        BLEManager.start_scan(duration_ms=0)
        self.assertTrue(BLEManager.is_advertising())
        self.assertTrue(BLEManager.is_scanning())

        self.assertTrue(BLEManager.suspend("owner-a"))
        self.assertFalse(BLEManager.is_advertising())
        self.assertFalse(BLEManager.is_scanning())
        self.assertEqual(BLEManager._scan_filters, [])
        self.assertFalse(BLEManager.suspend("owner-b"))
        self.assertFalse(BLEManager.resume("owner-b"))
        self.assertEqual(BLEManager._scan_filters, [])

        self.assertTrue(BLEManager.resume("owner-a"))
        self.assertTrue(BLEManager.is_advertising())
        self.assertTrue(BLEManager.is_scanning())
        ble = BLEManager.get_ble()
        self.assertEqual(ble._adv_data, adv)
        self.assertEqual(ble._adv_interval, 70000)
        self.assertFalse(ble._adv_connectable)
        self.assertEqual(len(BLEManager._scan_filters), 1)
        self.assertEqual(BLEManager._scan_filters[0]["name"], b"KeepMe")


class TestGattServer(BLEBase):
    def setUp(self):
        super().setUp()
        self._activate_and_mask()

    def test_singleton_and_register_handles(self):
        server = BLEManager.create_gatt_server()
        self.assertIs(server, BLEManager.get_gatt_server())
        self.assertIs(server, BLEManager.create_gatt_server())
        received = []
        server.add_service(
            0xAAA0,
            [(0xAAA1, BLEManager.FLAG_READ | BLEManager.FLAG_WRITE, 64)],
            on_handles=lambda handles: received.append(handles),
            owner_tag="svc-a",
        )
        server.add_service(0xBBB0, [(0xBBB1, BLEManager.FLAG_WRITE, 128)], owner_tag="svc-b")
        handles = server.register()
        self.assertEqual(len(handles), 2)
        self.assertEqual(len(handles[0]), 1)
        self.assertEqual(len(handles[1]), 1)
        self.assertNotEqual(handles[0][0], handles[1][0])
        self.assertTrue(server.is_registered())
        self.assertEqual(received, [handles[0]])
        ble = BLEManager.get_ble()
        self.assertEqual(ble._gatt_buffers[handles[1][0]], (128, False))
        self.assertEqual(ble.register_calls, 1)
        raised = False
        try:
            server.add_service(0xCCC0, [(0xCCC1, BLEManager.FLAG_WRITE)])
        except RuntimeError:
            raised = True
        self.assertTrue(raised)

    def test_add_service_expands_32bit_uuid_for_gatt(self):
        server = BLEManager.create_gatt_server()
        server.add_service(0x12345678, [(0x87654321, BLEManager.FLAG_WRITE)])
        raw_service = BLEManager.uuid_bytes("12345678-0000-1000-8000-00805F9B34FB")
        raw_char = BLEManager.uuid_bytes("87654321-0000-1000-8000-00805F9B34FB")
        self.assertEqual(server._service_defs[0][0], raw_service)
        self.assertEqual(server._service_defs[0][1][0][0], raw_char)

    def test_remove_owner_before_and_after_register(self):
        server = BLEManager.create_gatt_server()
        server.add_service(0xAAA0, [(0xAAA1, BLEManager.FLAG_WRITE)], owner_tag="a")
        server.add_service(0xBBB0, [(0xBBB1, BLEManager.FLAG_WRITE)], owner_tag="b")
        server.remove_owner("a")
        handles = server.register()
        self.assertEqual(len(handles), 1)
        raised = False
        try:
            server.remove_owner("b")
        except RuntimeError:
            raised = True
        self.assertTrue(raised)

    def test_probe_and_heal_after_radio_cycle(self):
        server = BLEManager.create_gatt_server()
        server.add_service(0xAAA0, [(0xAAA1, BLEManager.FLAG_WRITE)])
        first = server.register()
        ble = BLEManager.get_ble()
        self.assertEqual(ble.register_calls, 1)
        # Simulate a direct radio power cycle that leaves the manager unaware.
        ble.active(False)
        ble.active(True)
        second = server.register()
        self.assertEqual(ble.register_calls, 2)
        self.assertEqual(len(second), 1)
        self.assertEqual(len(first), 1)

    def test_on_write_default_and_per_handle_routing(self):
        server = BLEManager.create_gatt_server()
        server.add_service(0xAAA0, [(0xAAA1, BLEManager.FLAG_WRITE)])
        server.add_service(0xBBB0, [(0xBBB1, BLEManager.FLAG_WRITE)])
        handles = server.register()
        h1 = handles[0][0]
        h2 = handles[1][0]
        default_writes = []
        h1_writes = []
        h2_writes = []
        server.on_write(lambda conn, handle, value: default_writes.append((conn, handle, value)))
        server.on_write(lambda conn, handle, value: h1_writes.append((conn, handle, value)), h1)
        server.on_write(lambda conn, handle, value: h2_writes.append((conn, handle, value)), h2)
        BLEManager.Simulation.inject_central_connect(7, b"\x01\x02\x03\x04\x05\x06")
        BLEManager.Simulation.inject_gatt_write(7, h1, b"one")
        BLEManager.Simulation.inject_gatt_write(7, h2, b"two")
        self.assertEqual(len(default_writes), 0)
        self.assertEqual(h1_writes, [(7, h1, b"one")])
        self.assertEqual(h2_writes, [(7, h2, b"two")])

    def test_on_write_default_when_no_specific(self):
        server = BLEManager.create_gatt_server()
        server.add_service(0xAAA0, [(0xAAA1, BLEManager.FLAG_WRITE)])
        handles = server.register()
        writes = []
        server.on_write(lambda conn, handle, value: writes.append((conn, handle, value)))
        BLEManager.Simulation.inject_central_connect(7, b"\x01\x02\x03\x04\x05\x06")
        BLEManager.Simulation.inject_gatt_write(7, handles[0][0], b"hello")
        self.assertEqual(writes, [(7, handles[0][0], b"hello")])

    def test_on_read_request_returns_status_and_writes_value(self):
        server = BLEManager.create_gatt_server()
        server.add_service(0xAAA0, [(0xAAA1, BLEManager.FLAG_READ | BLEManager.FLAG_WRITE)])
        handles = server.register()
        h = handles[0][0]
        server.on_read(lambda conn, handle: b"dynamic")
        result = BLEManager._internal_irq(BLEManager.IRQ_GATTS_READ_REQUEST, (1, h))
        self.assertEqual(result, 0)
        self.assertEqual(server.read(h), b"dynamic")
        server.on_read(lambda conn, handle: 0x0B)
        result = BLEManager._internal_irq(BLEManager.IRQ_GATTS_READ_REQUEST, (1, h))
        self.assertEqual(result, 0x0B)

    def test_notify_and_indicate(self):
        server = BLEManager.create_gatt_server()
        server.add_service(0xAAA0, [(0xAAA1, BLEManager.FLAG_NOTIFY | BLEManager.FLAG_INDICATE)])
        handles = server.register()
        h = handles[0][0]
        events = []
        BLEManager.register_irq(lambda event, data: events.append((event, data)))
        server.notify(3, h, b"n")
        mock_ble = BLEManager.get_ble()
        self.assertEqual(mock_ble._notify_data, b"n")
        self.assertEqual(events, [])
        server.indicate(3, h, b"i")
        self.assertEqual(mock_ble._notify_data, b"i")
        self.assertEqual(events, [(BLEManager.IRQ_GATTS_INDICATE_DONE, (3, h, 0))])

    def test_register_on_handles_sees_registered_state(self):
        server = BLEManager.create_gatt_server()
        seen = []
        server.add_service(
            0xAAA0,
            [(0xAAA1, BLEManager.FLAG_WRITE)],
            on_handles=lambda handles: seen.append((handles, server.is_registered())),
        )
        server.register()
        self.assertTrue(len(seen) == 1)
        self.assertTrue(seen[0][1])

    def test_add_service_rejects_non_int_buffer_size(self):
        server = BLEManager.create_gatt_server()
        raised = False
        try:
            server.add_service(0xAAA0, [(0xAAA1, BLEManager.FLAG_WRITE, (0x2902,))])
        except ValueError:
            raised = True
        self.assertTrue(raised)
        self.assertEqual(server._service_defs, [])

    def test_radio_off_unregisters_and_clears_callbacks(self):
        server = BLEManager.create_gatt_server()
        server.add_service(0xAAA0, [(0xAAA1, BLEManager.FLAG_WRITE)])
        handles = server.register()
        self.assertTrue(server.is_registered())
        server.on_write(lambda conn, handle, value: None)
        server.on_read(lambda conn, handle: b"x")
        server.on_write(lambda conn, handle, value: None, handles[0][0])
        BLEManager.deactivate()
        self.assertFalse(server.is_registered())
        self.assertIsNone(server._default_write_cb)
        self.assertIsNone(server._default_read_cb)
        self.assertEqual(server._write_cbs, {})
        self.assertEqual(server._read_cbs, {})


class TestGattClient(BLEBase):
    def setUp(self):
        super().setUp()
        self._activate_and_mask()

    def test_create_and_close_removes_client(self):
        client = BLEManager.create_gatt_client()
        self.assertIsNotNone(client)
        self.assertFalse(client.is_connected)
        self.assertFalse(client.is_busy)
        self.assertEqual(len(BLEManager._gatt_clients), 1)
        client.close()
        self.assertEqual(len(BLEManager._gatt_clients), 0)

    def test_connect_disconnect_callbacks(self):
        events = []
        client = BLEManager.create_gatt_client()
        client.addr_type = 0
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.on_connect = lambda c: events.append("connect")
        client.on_disconnect = lambda c: events.append("disconnect")
        client.connect()
        self.assertTrue(client.is_connected)
        self.assertFalse(client.is_busy)
        client.disconnect()
        self.assertFalse(client.is_connected)
        self.assertEqual(events, ["connect", "disconnect"])
        client.close()

    def test_auto_discovery_with_int_target_and_bytes_uuid(self):
        ble = BLEManager.get_ble()
        ble.gattc_services = [(1, 20, b"\xe4\xb2")]
        ble.gattc_characteristics = [(9, 13, 10, 0x0008, b"\xe5\xb2")]
        events = []
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.target_service_uuid = 0xB2E4
        client.target_char_uuid = 0xB2E5
        client.on_connect = lambda c: events.append("connect")
        client.on_service_done = lambda c: events.append("service")
        client.on_char_done = lambda c: events.append("char")
        client.connect()
        self.assertEqual(events, ["connect", "service", "char"])
        self.assertEqual(client.value_handle, 10)
        self.assertEqual(len(client.services), 1)
        self.assertEqual(len(client.characteristics), 1)
        self.assertEqual(client.characteristics[0][0], 13)
        self.assertEqual(client.characteristics[0][1], 10)
        client.disconnect()
        client.close()

    def test_auto_discovery_128bit_string_target(self):
        ble = BLEManager.get_ble()
        ble.gattc_services = [(1, 20, b"\x9e\xca\xdc\x24\x0e\xe5\xa9\xe0\x93\xf3\xa3\xb5\x01\x00\x40\x6e")]
        ble.gattc_characteristics = [(11, 15, 12, 0x0010, b"\x9e\xca\xdc\x24\x0e\xe5\xa9\xe0\x93\xf3\xa3\xb5\x02\x00\x40\x6e")]
        got = []
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.target_service_uuid = "6E400001-B5A3-F393-E0A9-E50E24DCCA9E"
        client.target_char_uuid = "6E400002-B5A3-F393-E0A9-E50E24DCCA9E"
        client.on_char_done = lambda c: got.append(c.value_handle)
        client.connect()
        self.assertEqual(got, [12])
        client.disconnect()
        client.close()

    def test_service_not_found_disconnects_and_errors(self):
        ble = BLEManager.get_ble()
        ble.gattc_services = [(1, 20, 0x9999)]
        errors = []
        disconnects = []
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.target_service_uuid = 0xB2E4
        client.on_error = lambda c, msg: errors.append(msg)
        client.on_disconnect = lambda c: disconnects.append(True)
        client.connect()
        self.assertTrue(len(errors) > 0)
        self.assertIn("service not found", errors[0])
        self.assertEqual(len(disconnects), 1)
        self.assertFalse(client.is_connected)
        client.close()

    def test_characteristic_not_found_disconnects_and_errors(self):
        ble = BLEManager.get_ble()
        ble.gattc_services = [(1, 20, 0xB2E4)]
        ble.gattc_characteristics = [(9, 13, 10, 0x0008, 0x9999)]
        errors = []
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.target_service_uuid = 0xB2E4
        client.target_char_uuid = 0xB2E5
        client.on_error = lambda c, msg: errors.append(msg)
        client.connect()
        self.assertTrue(len(errors) > 0)
        self.assertIn("characteristic not found", errors[0])
        self.assertFalse(client.is_connected)
        client.close()

    def test_write_with_response(self):
        ble = BLEManager.get_ble()
        done = []
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.target_service_uuid = 0xB2E4
        client.target_char_uuid = 0xB2E5
        client.on_write_done = lambda c: done.append(c.last_status)
        client.connect()
        self.assertTrue(client.write(client.value_handle, b"hello", response=True))
        self.assertEqual(ble._gatt_buffer, b"hello")
        self.assertEqual(done, [0])
        client.write(client.value_handle, b"again", response=False)
        self.assertEqual(ble._gatt_buffer, b"again")
        self.assertEqual(done, [0, 0])
        client.disconnect()
        client.close()

    def test_read(self):
        ble = BLEManager.get_ble()
        ble._gatt_read_values[10] = b"read-value"
        reads = []
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.target_service_uuid = 0xB2E4
        client.target_char_uuid = 0xB2E5
        client.on_read_done = lambda c, handle, data: reads.append((handle, data))
        client.connect()
        self.assertTrue(client.read(client.value_handle))
        self.assertEqual(reads, [(10, b"read-value")])
        client.disconnect()
        client.close()

    def test_notify_filtered_by_conn_handle(self):
        ble = BLEManager.get_ble()
        got_a = []
        got_b = []
        client_a = BLEManager.create_gatt_client()
        client_a.addr = b"\xaa\xbb\xcc\xdd\xee\x01"
        client_a.on_notify = lambda c, handle, data: got_a.append((handle, data))
        client_b = BLEManager.create_gatt_client()
        client_b.addr = b"\xaa\xbb\xcc\xdd\xee\x02"
        client_b.on_notify = lambda c, handle, data: got_b.append((handle, data))
        client_a.connect()
        client_b.connect()
        conn_a = client_a._conn_handle
        conn_b = client_b._conn_handle
        self.assertNotEqual(conn_a, conn_b)
        BLEManager.Simulation.inject_gatt_notify(conn_a, 10, b"for-a")
        self.assertEqual(got_a, [(10, b"for-a")])
        self.assertEqual(got_b, [])
        BLEManager.Simulation.inject_gatt_notify(conn_b, 10, b"for-b")
        self.assertEqual(got_b, [(10, b"for-b")])
        client_a.disconnect()
        client_b.disconnect()
        client_a.close()
        client_b.close()

    def test_busy_flag_and_timeout(self):
        ble = BLEManager.get_ble()
        ble._auto_emit_connect = False
        errors = []
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.on_error = lambda c, msg: errors.append(msg)
        client.connect(timeout_ms=4321)
        self.assertEqual(ble.last_connect_timeout, 4321)
        self.assertTrue(client.is_busy)
        self.assertFalse(client.is_connected)
        # Deadline in the past -> watchdog expires and reports once.
        client._deadline = time.ticks_add(time.ticks_ms(), -10)
        self.assertFalse(client.is_busy)
        self.assertEqual(errors, ["connect timeout"])
        self.assertFalse(client.is_busy)
        self.assertEqual(errors, ["connect timeout"])
        # The timeout cancelled the pending NimBLE connect.
        self.assertIsNone(ble._pending_connect)
        client.close()

    def test_connect_failure_event_reports_error(self):
        ble = BLEManager.get_ble()
        ble._auto_emit_connect = False
        errors = []
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.on_error = lambda c, msg: errors.append(msg)
        client.connect(timeout_ms=5000)
        self.assertTrue(client.is_busy)
        ble.emit_peripheral_connect_failure()
        self.assertFalse(client.is_busy)
        self.assertFalse(client.is_connected)
        self.assertEqual(errors, ["connect failed"])
        client.close()

    def test_close_cancels_pending_connect(self):
        ble = BLEManager.get_ble()
        ble._auto_emit_connect = False
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.connect()
        self.assertIsNotNone(ble._pending_connect)
        client.close()
        self.assertIsNone(ble._pending_connect)
        self.assertFalse(client.is_busy)
        self.assertEqual(len(BLEManager._gatt_clients), 0)

    def test_char_only_discovery_scans_all_services(self):
        ble = BLEManager.get_ble()
        ble.gattc_services = [(1, 5, 0x1800), (6, 15, 0xB2E4)]
        ble.gattc_characteristics = [(11, 13, 12, 0x0008, 0xB2E5)]
        got = []
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.target_char_uuid = 0xB2E5
        client.on_char_done = lambda c: got.append(c.value_handle)
        client.connect()
        self.assertEqual(got, [12])
        self.assertEqual(ble.gattc_discover_char_calls, [(1, 0xFFFF)])
        client.disconnect()
        client.close()

    def test_discover_error_restores_state(self):
        ble = BLEManager.get_ble()
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.connect()

        def fail_services(conn_handle):
            raise OSError(11)

        ble.gattc_discover_services = fail_services
        raised = False
        try:
            client.discover_services()
        except OSError:
            raised = True
        self.assertTrue(raised)
        self.assertEqual(client._state, client._CONNECTED)
        client.disconnect()
        client.close()

    def test_second_connect_rejected_without_mutating_target(self):
        ble = BLEManager.get_ble()
        ble._auto_emit_connect = False
        client = BLEManager.create_gatt_client()
        client.addr_type = 0
        client.addr = b"\xaa\xbb\xcc\xdd\xee\x01"
        client.connect()
        raised = False
        try:
            client.connect(addr_type=1, addr="aa:bb:cc:dd:ee:02")
        except RuntimeError:
            raised = True
        self.assertTrue(raised)
        self.assertEqual(client.addr_type, 0)
        self.assertEqual(client.addr, b"\xaa\xbb\xcc\xdd\xee\x01")
        self.assertTrue(client.is_busy)
        self.assertEqual(ble._pending_connect, (0, b"\xaa\xbb\xcc\xdd\xee\x01"))
        client.close()

    def test_operations_while_connecting_keep_pending_connect(self):
        ble = BLEManager.get_ble()
        ble._auto_emit_connect = False
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.connect()
        self.assertFalse(client.discover_services())
        self.assertFalse(client.discover_characteristics(1, 0xFFFF))
        self.assertFalse(client.read(10))
        self.assertFalse(client.write(10, b"x"))
        self.assertTrue(client.is_busy)
        self.assertEqual(client._state, client._CONNECTING)
        self.assertEqual(ble._pending_connect, (0, b"\xaa\xbb\xcc\xdd\xee\xff"))
        ble.emit_peripheral_connect()
        self.assertTrue(client.is_connected)
        client.disconnect()
        client.close()

    def test_late_connect_after_cancel_is_disconnected(self):
        ble = BLEManager.get_ble()
        ble._auto_emit_connect = False
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.connect()
        client.disconnect()
        self.assertFalse(client.is_busy)
        self.assertIsNone(ble._pending_connect)
        ble.emit_peripheral_connect(conn_handle=9, addr_type=0, addr=client.addr)
        self.assertIn(9, ble.disconnect_calls)
        self.assertIsNone(ble._conn_handle)
        self.assertFalse(client.is_connected)
        client.close()

    def test_32bit_uuid_discovery_matches_128bit_base_result(self):
        ble = BLEManager.get_ble()
        svc_uuid = BLEManager.uuid_bytes("12345678-0000-1000-8000-00805F9B34FB")
        char_uuid = BLEManager.uuid_bytes("87654321-0000-1000-8000-00805F9B34FB")
        ble.gattc_services = [(1, 20, svc_uuid)]
        ble.gattc_characteristics = [(12, 14, 13, 0x0008, char_uuid)]
        got = []
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.target_service_uuid = 0x12345678
        client.target_char_uuid = 0x87654321
        client.on_char_done = lambda c: got.append(c.value_handle)
        client.connect()
        self.assertEqual(got, [13])
        client.disconnect()
        client.close()

    def test_pending_connect_completes_on_event(self):
        ble = BLEManager.get_ble()
        ble._auto_emit_connect = False
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.connect()
        self.assertTrue(client.is_busy)
        ble.emit_peripheral_connect()
        self.assertFalse(client.is_busy)
        self.assertTrue(client.is_connected)
        client.disconnect()
        client.close()

    def test_remote_disconnect_reports_once(self):
        disconnects = []
        client = BLEManager.create_gatt_client()
        client.addr = b"\xaa\xbb\xcc\xdd\xee\xff"
        client.on_disconnect = lambda c: disconnects.append(True)
        client.connect()
        conn = client._conn_handle
        BLEManager.get_ble().gap_disconnect(conn)
        self.assertEqual(len(disconnects), 1)
        self.assertFalse(client.is_connected)
        client.close()


class TestIRQ(BLEBase):
    def test_multiple_handlers_and_exception_isolation(self):
        received = []
        BLEManager.register_irq(lambda event, data: received.append("a"))
        BLEManager.register_irq(lambda event, data: 1 / 0)
        BLEManager.register_irq(lambda event, data: received.append("b"))
        BLEManager._internal_irq(BLEManager.IRQ_SCAN_DONE, None)
        self.assertEqual(received, ["a", "b"])

    def test_unregister_irq(self):
        received = []

        def handler(event, data):
            received.append(event)

        BLEManager.register_irq(handler)
        BLEManager.unregister_irq(handler)
        BLEManager._internal_irq(BLEManager.IRQ_SCAN_DONE, None)
        self.assertEqual(received, [])

    def test_return_value_irq_propagates(self):
        BLEManager.register_irq(lambda event, data: "first" if event == BLEManager.IRQ_GET_SECRET else None)
        BLEManager.register_irq(lambda event, data: "second")
        result = BLEManager._internal_irq(BLEManager.IRQ_GET_SECRET, (2, 0, b"\x01"))
        self.assertEqual(result, "first")
        result = BLEManager._internal_irq(BLEManager.IRQ_SET_SECRET, (2, b"\x01", b"\x02"))
        self.assertEqual(result, "second")

    def test_scan_result_copies_buffers(self):
        buf = bytearray(b"\x01\x02\x03\x04\x05\x06")
        adv_buf = bytearray(bytes([5, 0x09]) + b"Name")
        seen = []
        BLEManager.register_irq(lambda event, data: seen.append(data) if event == BLEManager.IRQ_SCAN_RESULT else None)
        ble = BLEManager.get_ble()
        ble._irq(BLEManager.IRQ_SCAN_RESULT, (0, buf, 0, -50, adv_buf))
        buf[0] = 0xFF
        adv_buf[2] = 0xFF
        addr_type, addr, adv_type, rssi, adv_data = seen[0]
        self.assertEqual(addr[0], 0x01)
        self.assertEqual(adv_data[2], ord("N"))

    def test_scan_result_with_none_adv_data(self):
        seen = []
        BLEManager.register_irq(lambda event, data: seen.append(data) if event == BLEManager.IRQ_SCAN_RESULT else None)
        BLEManager._internal_irq(BLEManager.IRQ_SCAN_RESULT, (0, b"\x01\x02\x03\x04\x05\x06", 0, -50, None))
        self.assertEqual(seen[0][4], b"")

    def test_recursion_guard(self):
        calls = []

        def handler(event, data):
            calls.append(event)
            BLEManager._internal_irq(BLEManager.IRQ_SCAN_DONE, None)

        BLEManager.register_irq(handler)
        BLEManager._internal_irq(BLEManager.IRQ_SCAN_DONE, None)
        self.assertTrue(len(calls) < 12)


if __name__ == "__main__":
    unittest.main()
