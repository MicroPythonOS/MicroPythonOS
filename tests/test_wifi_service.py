import unittest
import sys

if sys.platform != "esp32":
    # Add tests directory to path for network_test_helper
    sys.path.insert(0, "../tests")

    # Import network test helpers
    from network_test_helper import MockNetwork, MockTime

    from mpos.testing.mocks import HotspotMockNetwork, MockMpos, MockSharedPreferences

    # Inject mocks before importing WifiService
    sys.modules["mpos"] = MockMpos
    sys.modules["mpos.shared_preferences"] = MockMpos.shared_preferences
    sys.modules["mpos.time"] = MockMpos.time

    # Add path to wifi_service.py
    sys.path.append("lib/mpos/net")

    # Import WifiService
    from wifi_service import WifiService


class TestWifiServiceConnect(unittest.TestCase):
    """Test WifiService.connect() method."""

    def setUp(self):
        """Set up test fixtures."""
        if sys.platform == "esp32":
            self.skipTest("host unit test: needs the tests directory")
        MockSharedPreferences.reset_all()
        WifiService.access_points = {}
        WifiService.wifi_busy = False

    def tearDown(self):
        """Clean up after test."""
        WifiService.access_points = {}
        WifiService.wifi_busy = False

    def test_connect_to_saved_network(self):
        """Test connecting to a saved network."""
        mock_network = MockNetwork(connected=False)
        WifiService.access_points = {
            "TestNetwork": {"password": "testpass123"}
        }

        # Configure mock scan results
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        mock_wlan._scan_results = [(b"TestNetwork", -50, 1, 3, b"", 0)]

        # Mock connect to succeed immediately
        def mock_connect(ssid, password):
            mock_wlan._connected = True

        mock_wlan.connect = mock_connect

        result = WifiService.connect(network_module=mock_network, time_module=MockTime())

        self.assertTrue(result)

    def test_connect_with_no_saved_networks(self):
        """Test connecting when no networks are saved."""
        mock_network = MockNetwork(connected=False)
        WifiService.access_points = {}

        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        mock_wlan._scan_results = [(b"UnsavedNetwork", -50, 1, 3, b"", 0)]

        result = WifiService.connect(network_module=mock_network, time_module=MockTime())

        self.assertFalse(result)

    def test_connect_when_no_saved_networks_available(self):
        """Test connecting when saved networks aren't in range."""
        mock_network = MockNetwork(connected=False)
        WifiService.access_points = {
            "SavedNetwork": {"password": "password123"}
        }

        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        mock_wlan._scan_results = [(b"DifferentNetwork", -50, 1, 3, b"", 0)]

        result = WifiService.connect(network_module=mock_network, time_module=MockTime())

        self.assertFalse(result)


class TestWifiServiceAttemptConnecting(unittest.TestCase):
    """Test WifiService.attempt_connecting() method."""

    def setUp(self):
        if sys.platform == "esp32":
            self.skipTest("host unit test: needs the tests directory")
        # A hotspot restore left pending by another test would disconnect the
        # station on the failure paths and skew the disconnect() counts here.
        WifiService._needs_hotspot_restore = False

    def _without_hotspot(self):
        """MockNetwork's AP interface reads as active, which makes
        attempt_connecting() restore a 'hotspot' (and disconnect the station)
        on failure. Tests counting disconnect() calls pretend there is none."""
        original = WifiService.is_hotspot_enabled
        WifiService.is_hotspot_enabled = staticmethod(lambda network_module=None: False)
        self.addCleanup(lambda: setattr(WifiService, 'is_hotspot_enabled', original))

    def test_successful_connection(self):
        """Test successful WiFi connection."""
        mock_network = MockNetwork(connected=False)
        mock_time = MockTime()

        mock_wlan = mock_network.WLAN(mock_network.STA_IF)

        # Mock connect to succeed immediately
        call_count = [0]

        def mock_connect(ssid, password):
            pass  # Don't set connected yet

        def mock_isconnected():
            call_count[0] += 1
            if call_count[0] >= 2:
                return True
            return False

        mock_wlan.connect = mock_connect
        mock_wlan.isconnected = mock_isconnected

        result = WifiService.attempt_connecting(
            "TestSSID",
            "testpass",
            network_module=mock_network,
            time_module=mock_time
        )

        self.assertTrue(result)
        # Should not sleep once connected immediately
        self.assertEqual(len(mock_time.get_sleep_calls()), 0)

    def test_connection_timeout(self):
        """Test connection timeout after 13 attempts."""
        mock_network = MockNetwork(connected=False)
        mock_time = MockTime()

        mock_wlan = mock_network.WLAN(mock_network.STA_IF)

        # Connection never succeeds
        def mock_isconnected():
            return False

        mock_wlan.isconnected = mock_isconnected

        result = WifiService.attempt_connecting(
            "TestSSID",
            "testpass",
            network_module=mock_network,
            time_module=mock_time
        )

        self.assertFalse(result)
        # Should have slept 13 times
        self.assertEqual(len(mock_time.get_sleep_calls()), 13)

    def test_connection_timeout_follows_connect_timeout_s(self):
        """A board can lengthen the connection wait via CONNECT_TIMEOUT_S."""
        mock_network = MockNetwork(connected=False)
        mock_time = MockTime()

        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        mock_wlan.isconnected = lambda: False

        original = WifiService.CONNECT_TIMEOUT_S
        WifiService.CONNECT_TIMEOUT_S = 25
        try:
            result = WifiService.attempt_connecting(
                "TestSSID",
                "testpass",
                network_module=mock_network,
                time_module=mock_time
            )
        finally:
            WifiService.CONNECT_TIMEOUT_S = original

        self.assertFalse(result)
        self.assertEqual(len(mock_time.get_sleep_calls()), 25)

    def test_slow_connection_succeeds_within_longer_timeout(self):
        """A connection that only comes up after 18 s fails with the default
        13 s wait but succeeds once the timeout is raised to 25 s."""
        for timeout_s, expected in ((13, False), (25, True)):
            mock_network = MockNetwork(connected=False)
            mock_time = MockTime()

            mock_wlan = mock_network.WLAN(mock_network.STA_IF)
            checks = [0]

            def slow_isconnected():
                checks[0] += 1
                return checks[0] > 18  # up after ~18 one-second checks

            mock_wlan.isconnected = slow_isconnected
            mock_wlan.connect = lambda ssid, password: None

            original = WifiService.CONNECT_TIMEOUT_S
            WifiService.CONNECT_TIMEOUT_S = timeout_s
            try:
                result = WifiService.attempt_connecting(
                    "TestSSID",
                    "testpass",
                    network_module=mock_network,
                    time_module=mock_time
                )
            finally:
                WifiService.CONNECT_TIMEOUT_S = original

            self.assertEqual(result, expected, "timeout %s s" % timeout_s)

    def test_connection_up_at_end_of_wait_is_kept(self):
        """A connection that comes up during the last second of the wait
        succeeds instead of being reported as a timeout and torn down."""
        mock_network = MockNetwork(connected=False)
        mock_time = MockTime()

        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        timeout_s = WifiService.CONNECT_TIMEOUT_S
        # Up once the full wait has been slept
        mock_wlan.isconnected = lambda: len(mock_time.get_sleep_calls()) >= timeout_s

        result = WifiService.attempt_connecting(
            "TestSSID",
            "testpass",
            network_module=mock_network,
            time_module=mock_time
        )

        self.assertTrue(result)
        self.assertEqual(len(mock_time.get_sleep_calls()), timeout_s)

    def test_connection_aborted_when_wifi_disabled(self):
        """Test connection aborts if WiFi is disabled during attempt."""
        mock_network = MockNetwork(connected=False)
        mock_time = MockTime()

        mock_wlan = mock_network.WLAN(mock_network.STA_IF)

        # Never connected
        def mock_isconnected():
            return False

        # WiFi becomes inactive on 3rd check
        check_count = [0]

        def mock_active(state=None):
            if state is not None:
                mock_wlan._active = state
                return None
            check_count[0] += 1
            if check_count[0] >= 3:
                return False
            return True

        mock_wlan.isconnected = mock_isconnected
        mock_wlan.active = mock_active

        result = WifiService.attempt_connecting(
            "TestSSID",
            "testpass",
            network_module=mock_network,
            time_module=mock_time
        )

        self.assertFalse(result)
        # Should have checked less than 13 times (aborted early)
        self.assertTrue(check_count[0] < 13)
        # Should have slept only until abort
        self.assertEqual(len(mock_time.get_sleep_calls()), 2)

    def test_connection_error_handling(self):
        """Test handling of connection errors."""
        mock_network = MockNetwork(connected=False)
        mock_time = MockTime()

        mock_wlan = mock_network.WLAN(mock_network.STA_IF)

        def raise_error(ssid, password):
            raise Exception("Connection failed")

        mock_wlan.connect = raise_error

        result = WifiService.attempt_connecting(
            "TestSSID",
            "testpass",
            network_module=mock_network,
            time_module=mock_time
        )

        self.assertFalse(result)

    def test_switching_network_disconnects_first(self):
        """Test disconnect is called before connect when already connected (#220)."""
        mock_network = MockNetwork(connected=True)
        mock_time = MockTime()

        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        call_order = []

        def mock_connect(ssid, password):
            call_order.append("connect")

        def mock_disconnect():
            call_order.append("disconnect")

        mock_wlan.connect = mock_connect
        mock_wlan.disconnect = mock_disconnect

        WifiService.attempt_connecting(
            "NewSSID",
            "password",
            network_module=mock_network,
            time_module=mock_time
        )

        self.assertEqual(call_order, ["disconnect", "connect"],
                         "Must disconnect from current network before connecting to new one")

    def test_connect_cancels_pending_reconnect_first(self):
        """A retry loop left by a dropped or failed connection must be cancelled
        before connect(), even when not connected (connect() fails otherwise)."""
        mock_network = MockNetwork(connected=False)
        mock_time = MockTime()

        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        call_order = []

        def mock_connect(ssid, password):
            call_order.append("connect")
            mock_wlan._connected = True

        def mock_disconnect():
            call_order.append("disconnect")
            mock_wlan._connected = False

        mock_wlan.connect = mock_connect
        mock_wlan.disconnect = mock_disconnect

        result = WifiService.attempt_connecting(
            "TestSSID",
            "testpass",
            network_module=mock_network,
            time_module=mock_time
        )

        self.assertTrue(result)
        self.assertEqual(call_order, ["disconnect", "connect"])
        # no settle delay needed when there was no connection to leave
        self.assertFalse(0.5 in mock_time.get_sleep_calls())

    def test_connect_timeout_stops_background_retries(self):
        """After a timed-out attempt the driver must not be left retrying,
        or the next scan and connect are refused."""
        self._without_hotspot()
        mock_network = MockNetwork(connected=False)
        mock_time = MockTime()

        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        call_order = []

        def mock_connect(ssid, password):
            call_order.append("connect")  # never connects

        def mock_disconnect():
            call_order.append("disconnect")

        mock_wlan.connect = mock_connect
        mock_wlan.disconnect = mock_disconnect

        result = WifiService.attempt_connecting(
            "TestSSID",
            "testpass",
            network_module=mock_network,
            time_module=mock_time
        )

        self.assertFalse(result)
        self.assertEqual(call_order, ["disconnect", "connect", "disconnect"])

    def test_connect_error_stops_background_retries(self):
        """A connect() that raises must not leave a retry loop running either."""
        self._without_hotspot()
        mock_network = MockNetwork(connected=False)
        mock_time = MockTime()

        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        disconnects = [0]

        def raise_error(ssid, password):
            raise OSError("Wifi Internal Error")

        def mock_disconnect():
            disconnects[0] += 1

        mock_wlan.connect = raise_error
        mock_wlan.disconnect = mock_disconnect

        result = WifiService.attempt_connecting(
            "TestSSID",
            "testpass",
            network_module=mock_network,
            time_module=mock_time
        )

        self.assertFalse(result)
        self.assertEqual(disconnects[0], 2)  # before connect() and after the error

    def test_scan_cancels_pending_reconnect(self):
        """While the driver is still retrying a lost connection it refuses to
        scan (the ESP32-P4's hosted radio returns an empty list), so a scan
        must cancel that loop first."""
        mock_network = MockNetwork(connected=False)

        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        call_order = []
        retrying = [True]

        def mock_disconnect():
            call_order.append("disconnect")
            retrying[0] = False

        def mock_scan():
            call_order.append("scan")
            return [] if retrying[0] else [(b"Net", b"", 6, -60, 3, False)]

        mock_wlan.disconnect = mock_disconnect
        mock_wlan.scan = mock_scan

        networks = WifiService._scan_networks_raw(network_module=mock_network)

        self.assertEqual(call_order, ["disconnect", "scan"])
        self.assertEqual(len(networks), 1)

    def test_scan_keeps_an_established_connection(self):
        """Scanning while connected must not drop the connection."""
        mock_network = MockNetwork(connected=True)

        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        call_order = []

        def mock_disconnect():
            call_order.append("disconnect")

        def mock_scan():
            call_order.append("scan")
            return []

        mock_wlan.disconnect = mock_disconnect
        mock_wlan.scan = mock_scan

        WifiService._scan_networks_raw(network_module=mock_network)

        self.assertEqual(call_order, ["scan"])


class TestWifiServiceEmptyScanRescan(unittest.TestCase):
    """A scan straight after a radio restart that finds nothing is repeated
    once, 5 s later (#309)."""

    NET = (b"Home", b"", 1, -50, 3, False)

    def setUp(self):
        if sys.platform == "esp32":
            self.skipTest("host unit test: needs the tests directory")
        MockSharedPreferences.reset_all()
        WifiService.access_points = {}
        WifiService.wifi_busy = False
        WifiService._needs_hotspot_restore = False

    def tearDown(self):
        MockSharedPreferences.reset_all()
        WifiService.access_points = {}
        WifiService.wifi_busy = False
        WifiService._needs_hotspot_restore = False

    def _recording(self, connected, scan_results):
        """MockNetwork and MockTime that log the station's radio, disconnect,
        connect and scan calls and every sleep, in order. scan() returns the
        entries of scan_results in turn; the last one repeats."""
        mock_network = MockNetwork(connected=connected)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        mock_time = MockTime()
        calls = []
        results = list(scan_results)

        original_active = mock_wlan.active
        original_sleep = mock_time.sleep

        def mock_active(is_active=None):
            if is_active is not None:
                calls.append("active %s" % is_active)
            return original_active(is_active)

        def mock_disconnect():
            calls.append("disconnect")
            mock_wlan._connected = False

        def mock_connect(ssid, password):
            calls.append("connect %s" % ssid)
            mock_wlan._connected = True

        def mock_scan():
            calls.append("scan")
            return results.pop(0) if len(results) > 1 else results[0]

        def mock_sleep(seconds):
            calls.append("sleep %s" % seconds)
            original_sleep(seconds)

        mock_wlan.active = mock_active
        mock_wlan.disconnect = mock_disconnect
        mock_wlan.connect = mock_connect
        mock_wlan.scan = mock_scan
        mock_time.sleep = mock_sleep
        return mock_network, mock_time, calls

    def test_empty_scan_after_restart_is_repeated_after_5_s(self):
        """The second scan runs 5 s after the empty one, without another radio
        restart, and its result is the one returned."""
        mock_network, mock_time, calls = self._recording(False, [[], [self.NET]])

        networks = WifiService._scan_networks_raw(
            network_module=mock_network, time_module=mock_time
        )

        self.assertEqual(
            calls,
            ["active False", "active True", "disconnect", "scan", "sleep 5", "scan"],
        )
        self.assertEqual(networks, [self.NET])

    def test_empty_scan_after_restart_is_repeated_only_once(self):
        """When the second scan is empty too, the empty result is returned."""
        mock_network, mock_time, calls = self._recording(False, [[]])

        networks = WifiService._scan_networks_raw(
            network_module=mock_network, time_module=mock_time
        )

        self.assertEqual(
            calls,
            ["active False", "active True", "disconnect", "scan", "sleep 5", "scan"],
        )
        self.assertEqual(networks, [])

    def test_scan_that_finds_networks_is_not_repeated(self):
        mock_network, mock_time, calls = self._recording(False, [[self.NET]])

        networks = WifiService._scan_networks_raw(
            network_module=mock_network, time_module=mock_time
        )

        self.assertEqual(calls, ["active False", "active True", "disconnect", "scan"])
        self.assertEqual(mock_time.get_sleep_calls(), [])
        self.assertEqual(networks, [self.NET])

    def test_empty_scan_while_connected_is_not_repeated(self):
        """While connected the radio is not restarted, so an empty scan is
        returned as it is."""
        mock_network, mock_time, calls = self._recording(True, [[]])

        networks = WifiService._scan_networks_raw(
            network_module=mock_network, time_module=mock_time
        )

        self.assertEqual(calls, ["scan"])
        self.assertEqual(mock_time.get_sleep_calls(), [])
        self.assertEqual(networks, [])

    def test_connect_joins_a_network_found_by_the_second_scan(self):
        """auto_connect()'s path: connect() passes its time module on to the
        scan and tries the saved network the second scan found."""
        mock_network, mock_time, calls = self._recording(False, [[], [self.NET]])
        WifiService.access_points = {"Home": {"password": "home-pass"}}

        result = WifiService.connect(network_module=mock_network, time_module=mock_time)

        self.assertTrue(result)
        self.assertEqual(
            calls,
            [
                "active False", "active True", "disconnect", "scan", "sleep 5", "scan",
                "disconnect", "connect Home",
            ],
        )

    def test_scan_networks_repeats_an_empty_scan_while_holding_busy(self):
        """The Wi-Fi app's path: scan_networks() takes a time module too and
        keeps wifi_busy for both scans."""
        mock_network, mock_time, _ = self._recording(False, [[], [self.NET]])
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        recording_scan = mock_wlan.scan
        busy_during_scan = []

        def mock_scan():
            busy_during_scan.append(WifiService.is_busy())
            return recording_scan()

        mock_wlan.scan = mock_scan

        result = WifiService.scan_networks(network_module=mock_network, time_module=mock_time)

        self.assertEqual(result, ["Home"])
        self.assertEqual(mock_time.get_sleep_calls(), [5])
        self.assertEqual(busy_during_scan, [True, True])
        self.assertFalse(WifiService.is_busy())


class TestWifiServiceAutoConnect(unittest.TestCase):
    """Test WifiService.auto_connect() method."""

    def setUp(self):
        """Set up test fixtures."""
        if sys.platform == "esp32":
            self.skipTest("host unit test: needs the tests directory")
        MockSharedPreferences.reset_all()
        WifiService.access_points = {}
        WifiService.wifi_busy = False

    def tearDown(self):
        """Clean up after test."""
        WifiService.access_points = {}
        WifiService.wifi_busy = False
        MockSharedPreferences.reset_all()

    def test_auto_connect_with_no_saved_networks(self):
        """Test auto_connect when no networks are saved."""
        WifiService.auto_connect()

        # Should exit early
        self.assertEqual(len(WifiService.access_points), 0)

    def test_auto_connect_when_wifi_busy(self):
        """Test auto_connect aborts when WiFi is busy."""
        # Save a network
        prefs = MockSharedPreferences("com.micropythonos.system.wifiservice")
        editor = prefs.edit()
        editor.put_dict("access_points", {"TestNet": {"password": "pass"}})
        editor.commit()

        # Set WiFi as busy
        WifiService.wifi_busy = True

        result = WifiService.auto_connect()
        self.assertTrue(result is WifiService._AUTO_CONNECT_BUSY)

        # Should still be busy (not changed)
        self.assertTrue(WifiService.wifi_busy)

    def test_auto_connect_desktop_mode(self):
        """Test auto_connect in desktop mode (no network module)."""
        mock_time = MockTime()

        # Save a network
        prefs = MockSharedPreferences("com.micropythonos.system.wifiservice")
        editor = prefs.edit()
        editor.put_dict("access_points", {"TestNet": {"password": "pass"}})
        editor.commit()

        WifiService.auto_connect(network_module=None, time_module=mock_time)

        # Should have "slept" to simulate connection
        self.assertTrue(len(mock_time.get_sleep_calls()) > 0)
        # Should clear wifi_busy flag
        self.assertFalse(WifiService.wifi_busy)


class TestWifiServiceIsConnected(unittest.TestCase):
    """Test WifiService.is_connected() method."""

    def setUp(self):
        """Set up test fixtures."""
        if sys.platform == "esp32":
            self.skipTest("host unit test: needs the tests directory")
        WifiService.wifi_busy = False

    def tearDown(self):
        """Clean up after test."""
        WifiService.wifi_busy = False

    def test_is_connected_when_connected(self):
        """Test is_connected returns True when WiFi is connected."""
        mock_network = MockNetwork(connected=True)

        result = WifiService.is_connected(network_module=mock_network)

        self.assertTrue(result)

    def test_is_connected_when_disconnected(self):
        """Test is_connected returns False when WiFi is disconnected."""
        mock_network = HotspotMockNetwork()
        ap_wlan = mock_network.WLAN(mock_network.AP_IF)
        ap_wlan.active(False)

        result = WifiService.is_connected(network_module=mock_network)

        self.assertFalse(result)

    def test_is_connected_when_wifi_busy(self):
        """Test is_connected returns False when WiFi is busy."""
        mock_network = MockNetwork(connected=True)
        WifiService.wifi_busy = True

        result = WifiService.is_connected(network_module=mock_network)

        # Should return False even though connected
        self.assertFalse(result)

    def test_is_connected_when_hotspot_enabled(self):
        """Test is_connected checks AP state when hotspot is enabled."""
        mock_network = HotspotMockNetwork()
        ap_wlan = mock_network.WLAN(mock_network.AP_IF)
        ap_wlan.active(True)
        WifiService.hotspot_enabled = True

        result = WifiService.is_connected(network_module=mock_network)

        self.assertTrue(result)

    def test_is_connected_desktop_mode(self):
        """Test is_connected in desktop mode."""
        result = WifiService.is_connected(network_module=None)

        # Desktop mode always returns True
        self.assertTrue(result)


class TestWifiServiceNetworkManagement(unittest.TestCase):
    """Test network save/forget functionality."""

    def setUp(self):
        """Set up test fixtures."""
        if sys.platform == "esp32":
            self.skipTest("host unit test: needs the tests directory")
        MockSharedPreferences.reset_all()
        WifiService.access_points = {}

    def tearDown(self):
        """Clean up after test."""
        WifiService.access_points = {}
        MockSharedPreferences.reset_all()

    def test_save_network(self):
        """Test saving a network."""
        WifiService.save_network("MyNetwork", "mypassword123")

        # Should be in class-level cache
        self.assertTrue("MyNetwork" in WifiService.access_points)
        self.assertEqual(WifiService.access_points["MyNetwork"]["password"], "mypassword123")

        # Should be persisted
        prefs = MockSharedPreferences("com.micropythonos.system.wifiservice")
        saved = prefs.get_dict("access_points")
        self.assertTrue("MyNetwork" in saved)

    def test_save_network_updates_existing(self):
        """Test updating an existing saved network."""
        WifiService.save_network("MyNetwork", "oldpassword")
        WifiService.save_network("MyNetwork", "newpassword")

        # Should have new password
        self.assertEqual(WifiService.access_points["MyNetwork"]["password"], "newpassword")

    def test_forget_network(self):
        """Test forgetting a saved network."""
        WifiService.save_network("MyNetwork", "mypassword")

        result = WifiService.forget_network("MyNetwork")

        self.assertTrue(result)
        self.assertFalse("MyNetwork" in WifiService.access_points)

    def test_forget_nonexistent_network(self):
        """Test forgetting a network that doesn't exist."""
        result = WifiService.forget_network("NonExistent")

        self.assertFalse(result)

    def test_get_saved_networks(self):
        """Test getting list of saved networks."""
        WifiService.save_network("Network1", "pass1")
        WifiService.save_network("Network2", "pass2")
        WifiService.save_network("Network3", "pass3")

        saved = WifiService.get_saved_networks()

        self.assertEqual(len(saved), 3)
        self.assertTrue("Network1" in saved)
        self.assertTrue("Network2" in saved)
        self.assertTrue("Network3" in saved)

    def test_get_saved_networks_empty(self):
        """Test getting saved networks when none exist."""
        saved = WifiService.get_saved_networks()

        self.assertEqual(len(saved), 0)


class TestWifiServiceHotspot(unittest.TestCase):
    """Test hotspot configuration and mode switching."""

    def setUp(self):
        """Set up test fixtures."""
        if sys.platform == "esp32":
            self.skipTest("host unit test: needs the tests directory")
        MockSharedPreferences.reset_all()
        WifiService.hotspot_enabled = False
        WifiService.wifi_busy = False
        WifiService._needs_hotspot_restore = False

    def tearDown(self):
        """Clean up after test."""
        WifiService.hotspot_enabled = False
        WifiService.wifi_busy = False
        WifiService._needs_hotspot_restore = False
        MockSharedPreferences.reset_all()

    def test_enable_hotspot_applies_config(self):
        """Test enable_hotspot reads config and configures AP."""
        prefs = MockSharedPreferences("com.micropythonos.settings.hotspot")
        editor = prefs.edit()
        editor.put_bool("enabled", True)
        editor.put_string("ssid", "MyAP")
        editor.put_string("password", "ap-pass")
        editor.put_string("authmode", "wpa2")
        editor.commit()

        mock_network = HotspotMockNetwork()
        ap_wlan = mock_network.WLAN(mock_network.AP_IF)
        sta_wlan = mock_network.WLAN(mock_network.STA_IF)
        sta_wlan.active(True)
        sta_wlan._connected = True

        result = WifiService.enable_hotspot(network_module=mock_network)

        self.assertTrue(result)
        self.assertTrue(WifiService.hotspot_enabled)
        self.assertTrue(ap_wlan.active())
        self.assertFalse(sta_wlan.active())
        self.assertEqual(ap_wlan._config.get("essid"), "MyAP")
        self.assertEqual(ap_wlan._config.get("authmode"), mock_network.AUTH_WPA2_PSK)
        self.assertEqual(ap_wlan._config.get("password"), "ap-pass")

    def test_enable_hotspot_respects_busy_flag(self):
        """Test enable_hotspot returns False when WiFi is busy."""
        WifiService.wifi_busy = True
        mock_network = HotspotMockNetwork()

        result = WifiService.enable_hotspot(network_module=mock_network)

        self.assertFalse(result)
        self.assertFalse(WifiService.hotspot_enabled)

    def test_disable_hotspot_deactivates_ap(self):
        """Test disable_hotspot turns off AP and updates flag."""
        mock_network = HotspotMockNetwork()
        ap_wlan = mock_network.WLAN(mock_network.AP_IF)
        ap_wlan.active(True)
        WifiService.hotspot_enabled = True

        WifiService.disable_hotspot(network_module=mock_network)

        self.assertFalse(ap_wlan.active())
        self.assertFalse(WifiService.hotspot_enabled)

    def test_enable_hotspot_desktop_mode(self):
        """Test enable_hotspot in desktop mode uses simulated flag."""
        result = WifiService.enable_hotspot(network_module=None)

        self.assertTrue(result)
        self.assertTrue(WifiService.hotspot_enabled)

    def test_disable_hotspot_desktop_mode(self):
        """Test disable_hotspot in desktop mode uses simulated flag."""
        WifiService.hotspot_enabled = True

        WifiService.disable_hotspot(network_module=None)

        self.assertFalse(WifiService.hotspot_enabled)

    def test_auto_connect_with_hotspot_enabled_prefers_ap_mode(self):
        """Test auto_connect uses hotspot mode when enabled in config."""
        prefs = MockSharedPreferences("com.micropythonos.settings.hotspot")
        editor = prefs.edit()
        editor.put_bool("enabled", True)
        editor.commit()

        mock_network = HotspotMockNetwork()

        WifiService.auto_connect(network_module=mock_network, time_module=MockTime())

        ap_wlan = mock_network.WLAN(mock_network.AP_IF)
        self.assertTrue(ap_wlan.active())
        self.assertTrue(WifiService.hotspot_enabled)

    def test_attempt_connecting_temporarily_disables_hotspot(self):
        """Test STA connect disables hotspot and leaves it off on success."""
        mock_network = HotspotMockNetwork()
        ap_wlan = mock_network.WLAN(mock_network.AP_IF)
        ap_wlan.active(True)
        WifiService.hotspot_enabled = True

        sta_wlan = mock_network.WLAN(mock_network.STA_IF)
        call_count = [0]

        def mock_isconnected():
            call_count[0] += 1
            return call_count[0] >= 1

        sta_wlan.isconnected = mock_isconnected

        result = WifiService.attempt_connecting(
            "TestSSID",
            "pass",
            network_module=mock_network,
            time_module=MockTime(),
        )

        self.assertTrue(result)
        self.assertFalse(WifiService.hotspot_enabled)
        self.assertFalse(ap_wlan.active())

    def test_attempt_connecting_restores_hotspot_on_timeout(self):
        """Test STA connect restores hotspot when connection times out."""
        mock_network = HotspotMockNetwork()
        ap_wlan = mock_network.WLAN(mock_network.AP_IF)
        ap_wlan.active(True)
        WifiService.hotspot_enabled = True

        sta_wlan = mock_network.WLAN(mock_network.STA_IF)

        def mock_isconnected():
            return False

        sta_wlan.isconnected = mock_isconnected

        result = WifiService.attempt_connecting(
            "TestSSID",
            "pass",
            network_module=mock_network,
            time_module=MockTime(),
        )

        self.assertFalse(result)
        self.assertTrue(WifiService.hotspot_enabled)
        self.assertTrue(ap_wlan.active())

    def test_attempt_connecting_restores_hotspot_on_abort(self):
        """Test STA connect restores hotspot if WiFi is disabled mid-try."""
        mock_network = HotspotMockNetwork()
        ap_wlan = mock_network.WLAN(mock_network.AP_IF)
        ap_wlan.active(True)
        WifiService.hotspot_enabled = True

        sta_wlan = mock_network.WLAN(mock_network.STA_IF)

        def mock_isconnected():
            return False

        def mock_active(state=None):
            if state is not None:
                sta_wlan._active = state
                return None
            return False

        sta_wlan.isconnected = mock_isconnected
        sta_wlan.active = mock_active

        result = WifiService.attempt_connecting(
            "TestSSID",
            "pass",
            network_module=mock_network,
            time_module=MockTime(),
        )

        self.assertFalse(result)
        self.assertTrue(WifiService.hotspot_enabled)
        self.assertTrue(ap_wlan.active())


class TestWifiServiceTemporaryDisable(unittest.TestCase):
    """Test temporarily_disable/temporarily_enable behavior."""

    def setUp(self):
        """Set up test fixtures."""
        if sys.platform == "esp32":
            self.skipTest("host unit test: needs the tests directory")
        WifiService.wifi_busy = False
        WifiService._temp_disable_state = None
        WifiService.hotspot_enabled = False

    def tearDown(self):
        """Clean up after test."""
        WifiService.wifi_busy = False
        WifiService._temp_disable_state = None
        WifiService.hotspot_enabled = False

    def test_temporarily_disable_raises_when_busy(self):
        """Test temporarily_disable raises if wifi_busy is set."""
        WifiService.wifi_busy = True

        with self.assertRaises(RuntimeError):
            WifiService.temporarily_disable(network_module=HotspotMockNetwork())

    def test_temporarily_disable_disconnects_and_tracks_state(self):
        """Test temporarily_disable stores state and disconnects."""
        mock_network = HotspotMockNetwork()
        sta_wlan = mock_network.WLAN(mock_network.STA_IF)
        ap_wlan = mock_network.WLAN(mock_network.AP_IF)
        sta_wlan._connected = True
        ap_wlan.active(True)
        WifiService.hotspot_enabled = True

        disconnect_called = [False]

        def mock_disconnect(network_module=None):
            disconnect_called[0] = True

        original_disconnect = WifiService.disconnect
        WifiService.disconnect = mock_disconnect
        try:
            was_connected = WifiService.temporarily_disable(network_module=mock_network)
        finally:
            WifiService.disconnect = original_disconnect

        self.assertTrue(was_connected)
        self.assertTrue(WifiService.wifi_busy)
        self.assertEqual(
            WifiService._temp_disable_state,
            {"was_connected": True, "hotspot_was_enabled": True},
        )
        self.assertTrue(disconnect_called[0])

    def test_temporarily_enable_restores_hotspot_and_reconnects(self):
        """Test temporarily_enable restores hotspot and triggers reconnect."""
        mock_network = HotspotMockNetwork()
        WifiService._temp_disable_state = {"was_connected": True, "hotspot_was_enabled": True}
        WifiService.wifi_busy = True

        thread_calls = []

        class MockThreadModule:
            @staticmethod
            def start_new_thread(func, args):
                thread_calls.append((func, args))

        original_thread = sys.modules.get("_thread")
        sys.modules["_thread"] = MockThreadModule

        try:
            WifiService.temporarily_enable(True, network_module=mock_network)
        finally:
            if original_thread is not None:
                sys.modules["_thread"] = original_thread
            else:
                sys.modules.pop("_thread", None)

        ap_wlan = mock_network.WLAN(mock_network.AP_IF)
        self.assertFalse(WifiService.wifi_busy)
        self.assertIsNone(WifiService._temp_disable_state)
        self.assertTrue(ap_wlan.active())
        self.assertTrue(WifiService.hotspot_enabled)
        self.assertEqual(thread_calls[0][0], WifiService.auto_connect)


class TestWifiServiceIPv4Info(unittest.TestCase):
    """Test IPv4 info accessors for AP/STA modes."""

    def setUp(self):
        """Set up test fixtures."""
        if sys.platform == "esp32":
            self.skipTest("host unit test: needs the tests directory")
        WifiService.wifi_busy = False
        WifiService.hotspot_enabled = False

    def tearDown(self):
        """Clean up after test."""
        WifiService.wifi_busy = False
        WifiService.hotspot_enabled = False

    def test_get_ipv4_info_from_ap_when_hotspot_enabled(self):
        """Test IPv4 getters use AP info when hotspot is enabled."""
        mock_network = HotspotMockNetwork()
        ap_wlan = mock_network.WLAN(mock_network.AP_IF)
        ap_wlan.active(True)
        ap_wlan.ifconfig(("192.168.4.1", "255.255.255.0", "192.168.4.1", "8.8.4.4"))
        WifiService.hotspot_enabled = True

        address = WifiService.get_ipv4_address(network_module=mock_network)
        gateway = WifiService.get_ipv4_gateway(network_module=mock_network)

        self.assertEqual(address, "192.168.4.1")
        self.assertEqual(gateway, "192.168.4.1")

    def test_get_ipv4_info_returns_none_when_busy(self):
        """Test IPv4 getters return None when wifi_busy is set."""
        WifiService.wifi_busy = True

        address = WifiService.get_ipv4_address(network_module=HotspotMockNetwork())
        gateway = WifiService.get_ipv4_gateway(network_module=HotspotMockNetwork())

        self.assertIsNone(address)
        self.assertIsNone(gateway)

    def test_get_ipv4_info_desktop_mode(self):
        """Test IPv4 getters return simulated values in desktop mode."""
        address = WifiService.get_ipv4_address(network_module=None)
        gateway = WifiService.get_ipv4_gateway(network_module=None)

        self.assertEqual(address, "127.0.0.1")
        self.assertEqual(gateway, "")

    def test_get_ipv4_netmask_returns_none_when_busy(self):
        WifiService.wifi_busy = True
        self.assertIsNone(WifiService.get_ipv4_netmask(network_module=HotspotMockNetwork()))

    def test_get_ipv4_netmask_desktop_mode(self):
        self.assertEqual(WifiService.get_ipv4_netmask(network_module=None), "255.255.255.0")

    def test_get_ipv4_value_tuple_index_sta_mode(self):
        WifiService.hotspot_enabled = False
        mock_network = MockNetwork(connected=True)
        mock_network.WLAN(mock_network.AP_IF).active(False)

        self.assertEqual(WifiService._get_ipv4_value(
            network_module=mock_network, ap_index=0, sta_key="addr4",
            desktop_value="127.0.0.1", label="address", tuple_index=0,
        ), "192.168.1.100")

        self.assertEqual(WifiService._get_ipv4_value(
            network_module=mock_network, ap_index=0, sta_key="addr4",
            desktop_value="127.0.0.1", label="netmask", tuple_index=1,
        ), "255.255.255.0")

        self.assertEqual(WifiService._get_ipv4_value(
            network_module=mock_network, ap_index=0, sta_key="addr4",
            desktop_value="127.0.0.1", label="gateway", tuple_index=2,
        ), "192.168.1.1")

    def test_get_ipv4_netmask_from_ap_when_hotspot_enabled(self):
        mock_network = HotspotMockNetwork()
        ap_wlan = mock_network.WLAN(mock_network.AP_IF)
        ap_wlan.active(True)
        ap_wlan.ifconfig(("10.0.0.1", "255.255.0.0", "10.0.0.1", "8.8.8.8"))
        WifiService.hotspot_enabled = True

        netmask = WifiService.get_ipv4_netmask(network_module=mock_network)
        self.assertEqual(netmask, "255.255.0.0")


class TestWifiServiceDisconnect(unittest.TestCase):
    """Test WifiService.disconnect() method."""

    def setUp(self):
        if sys.platform == "esp32":
            self.skipTest("host unit test: needs the tests directory")

    def test_disconnect(self):
        """Test disconnecting from WiFi."""
        mock_network = MockNetwork(connected=True)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)

        # Track calls
        disconnect_called = [False]
        active_false_called = [False]

        def mock_disconnect():
            disconnect_called[0] = True

        def mock_active(state=None):
            if state is False:
                active_false_called[0] = True
            return True if state is None else None

        mock_wlan.disconnect = mock_disconnect
        mock_wlan.active = mock_active

        WifiService.disconnect(network_module=mock_network)

        # Should have called both
        self.assertTrue(disconnect_called[0])
        self.assertTrue(active_false_called[0])

    def test_disconnect_disables_ap(self):
        """Test disconnect also disables AP and clears hotspot flag."""
        mock_network = HotspotMockNetwork()
        ap_wlan = mock_network.WLAN(mock_network.AP_IF)
        sta_wlan = mock_network.WLAN(mock_network.STA_IF)
        ap_wlan.active(True)
        sta_wlan._connected = True

        WifiService.hotspot_enabled = True

        WifiService.disconnect(network_module=mock_network)

        self.assertFalse(ap_wlan.active())
        self.assertFalse(WifiService.hotspot_enabled)

    def test_disconnect_desktop_mode(self):
        """Test disconnect in desktop mode."""
        # Should not raise an error
        WifiService.disconnect(network_module=None)


class TestWifiServiceRSSISorting(unittest.TestCase):
    """Test RSSI-based network prioritization."""

    def setUp(self):
        """Set up test fixtures."""
        if sys.platform == "esp32":
            self.skipTest("host unit test: needs the tests directory")
        MockSharedPreferences.reset_all()
        WifiService.access_points = {}
        WifiService.wifi_busy = False

    def tearDown(self):
        """Clean up after tests."""
        WifiService.access_points = {}
        WifiService.wifi_busy = False
        MockSharedPreferences.reset_all()

    def test_networks_sorted_by_rssi_strongest_first(self):
        """Test that networks are sorted by RSSI with strongest first."""
        # Create mock networks with different RSSI values
        # Format: (ssid, bssid, channel, rssi, security, hidden)
        mock_network = MockNetwork(connected=False)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)

        # Unsorted networks (weak, strong, medium)
        mock_wlan._scan_results = [
            (b'WeakNetwork', b'\xaa\xbb\xcc\xdd\xee\xff', 6, -85, 3, False),
            (b'StrongNetwork', b'\x11\x22\x33\x44\x55\x66', 1, -45, 3, False),
            (b'MediumNetwork', b'\x77\x88\x99\xaa\xbb\xcc', 11, -65, 3, False),
        ]

        # Configure all as saved networks
        WifiService.access_points = {
            'WeakNetwork': {'password': 'weak123'},
            'StrongNetwork': {'password': 'strong123'},
            'MediumNetwork': {'password': 'medium123'}
        }

        # Track connection attempts
        connection_attempts = []

        def mock_connect(ssid, password):
            connection_attempts.append(ssid)
            # Succeed on first attempt
            mock_wlan._connected = True

        mock_wlan.connect = mock_connect

        result = WifiService.connect(network_module=mock_network, time_module=MockTime())

        self.assertTrue(result)
        # Should try strongest first (-45 dBm)
        self.assertEqual(connection_attempts[0], 'StrongNetwork')
        # Should only try one (first succeeds)
        self.assertEqual(len(connection_attempts), 1)

    def test_multiple_networks_tried_in_rssi_order(self):
        """Test that multiple networks are tried in RSSI order when first fails."""
        mock_network = MockNetwork(connected=False)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)

        # Three networks with different signal strengths
        mock_wlan._scan_results = [
            (b'BadNetwork1', b'\xaa\xbb\xcc\xdd\xee\xff', 1, -40, 3, False),
            (b'BadNetwork2', b'\x11\x22\x33\x44\x55\x66', 6, -50, 3, False),
            (b'GoodNetwork', b'\x77\x88\x99\xaa\xbb\xcc', 11, -60, 3, False),
        ]

        WifiService.access_points = {
            'BadNetwork1': {'password': 'pass1'},
            'BadNetwork2': {'password': 'pass2'},
            'GoodNetwork': {'password': 'pass3'}
        }

        # Track attempts and make first two fail
        connection_attempts = []

        def mock_connect(ssid, password):
            connection_attempts.append(ssid)
            # Only succeed on third attempt
            if len(connection_attempts) >= 3:
                mock_wlan._connected = True

        mock_wlan.connect = mock_connect

        result = WifiService.connect(network_module=mock_network, time_module=MockTime())

        self.assertTrue(result)
        # Verify order: strongest to weakest
        self.assertEqual(connection_attempts[0], 'BadNetwork1')  # RSSI -40
        self.assertEqual(connection_attempts[1], 'BadNetwork2')  # RSSI -50
        self.assertEqual(connection_attempts[2], 'GoodNetwork')  # RSSI -60
        self.assertEqual(len(connection_attempts), 3)

    def test_duplicate_ssid_strongest_tried_first(self):
        """Test that with duplicate SSIDs, strongest signal is tried first."""
        mock_network = MockNetwork(connected=False)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)

        # Real-world scenario: Multiple APs with same SSID
        mock_wlan._scan_results = [
            (b'MyNetwork', b'\xaa\xbb\xcc\xdd\xee\xff', 1, -70, 3, False),
            (b'MyNetwork', b'\x11\x22\x33\x44\x55\x66', 6, -50, 3, False),  # Strongest
            (b'MyNetwork', b'\x77\x88\x99\xaa\xbb\xcc', 11, -85, 3, False),
        ]

        WifiService.access_points = {
            'MyNetwork': {'password': 'mypass123'}
        }

        connection_attempts = []

        def mock_connect(ssid, password):
            connection_attempts.append(ssid)
            # Succeed on first
            mock_wlan._connected = True

        mock_wlan.connect = mock_connect

        result = WifiService.connect(network_module=mock_network, time_module=MockTime())

        self.assertTrue(result)
        # Should only try once (first is strongest and succeeds)
        self.assertEqual(len(connection_attempts), 1)
        self.assertEqual(connection_attempts[0], 'MyNetwork')

    def test_rssi_order_with_real_scan_data(self):
        """Test with real scan data from actual ESP32 device."""
        mock_network = MockNetwork(connected=False)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)

        # Real scan output from user's example
        mock_wlan._scan_results = [
            (b'telenet-BD74DC2', b'TgQ>t\xe2', 11, -70, 3, False),
            (b'Galaxy S10+66bf', b'b\x19\xdf\xef\xb0\x2f', 11, -83, 3, False),
            (b'DIRECT-83-HP OfficeJet Pro 7740', b'\x1a`$dk\x82', 1, -87, 3, False),
            (b'Proximus-Home-596452', b'\xcc\x00\xf1j}\x92', 1, -93, 3, False),
            (b'BASE-9104322', b'4,\xc4\xe7\x01\xb2', 1, -94, 3, False),
        ]

        # Save several networks
        WifiService.access_points = {
            'Galaxy S10+66bf': {'password': 'pass4'},
            'BASE-9104322': {'password': 'pass5'}
        }

        # Track attempts and fail first to see ordering
        connection_attempts = []

        def mock_connect(ssid, password):
            connection_attempts.append(ssid)
            # Succeed on second attempt
            if len(connection_attempts) >= 2:
                mock_wlan._connected = True

        mock_wlan.connect = mock_connect

        result = WifiService.connect(network_module=mock_network, time_module=MockTime())

        self.assertTrue(result)
        # Expected order: Galaxy (-83), BASE-9104322 (-94)
        self.assertEqual(connection_attempts[0], 'Galaxy S10+66bf')
        self.assertEqual(connection_attempts[1], 'BASE-9104322')
        self.assertEqual(len(connection_attempts), 2)

    def test_sorting_preserves_network_data_integrity(self):
        """Test that sorting doesn't corrupt or lose network data."""
        mock_network = MockNetwork(connected=False)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)

        # Networks with various attributes
        mock_wlan._scan_results = [
            (b'Net3', b'\xaa\xaa\xaa\xaa\xaa\xaa', 11, -90, 3, False),
            (b'Net1', b'\xbb\xbb\xbb\xbb\xbb\xbb', 1, -40, 7, True),  # Hidden
            (b'Net2', b'\xcc\xcc\xcc\xcc\xcc\xcc', 6, -60, 2, False),
        ]

        WifiService.access_points = {
            'Net1': {'password': 'p1'},
            'Net2': {'password': 'p2'},
            'Net3': {'password': 'p3'}
        }

        # Track attempts to verify all are tried
        connection_attempts = []

        def mock_connect(ssid, password):
            connection_attempts.append(ssid)
            # Never succeed, try all
            pass

        mock_wlan.connect = mock_connect

        result = WifiService.connect(network_module=mock_network, time_module=MockTime())

        self.assertFalse(result)  # No connection succeeded
        # Verify all 3 were attempted in RSSI order
        self.assertEqual(len(connection_attempts), 3)
        self.assertEqual(connection_attempts[0], 'Net1')  # RSSI -40
        self.assertEqual(connection_attempts[1], 'Net2')  # RSSI -60
        self.assertEqual(connection_attempts[2], 'Net3')  # RSSI -90

    def test_no_saved_networks_in_scan(self):
        """Test behavior when scan finds no saved networks."""
        mock_network = MockNetwork(connected=False)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)

        mock_wlan._scan_results = [
            (b'UnknownNet1', b'\xaa\xbb\xcc\xdd\xee\xff', 1, -50, 3, False),
            (b'UnknownNet2', b'\x11\x22\x33\x44\x55\x66', 6, -60, 3, False),
        ]

        WifiService.access_points = {
            'SavedNetwork': {'password': 'pass123'}
        }

        connection_attempts = []

        def mock_connect(ssid, password):
            connection_attempts.append(ssid)

        mock_wlan.connect = mock_connect

        result = WifiService.connect(network_module=mock_network, time_module=MockTime())

        self.assertFalse(result)
        # No attempts should be made
        self.assertEqual(len(connection_attempts), 0)

    def test_rssi_logging_shows_signal_strength(self):
        """Test that RSSI value is logged during scan (for debugging)."""
        # This is more of a documentation test to verify the log format
        mock_network = MockNetwork(connected=False)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)

        mock_wlan._scan_results = [
            (b'TestNet', b'\xaa\xbb\xcc\xdd\xee\xff', 1, -55, 3, False),
        ]

        WifiService.access_points = {
            'TestNet': {'password': 'pass'}
        }

        # The connect method now logs "Found network 'TestNet' (RSSI: -55 dBm)"
        # This test just verifies it doesn't crash
        result = WifiService.connect(network_module=mock_network, time_module=MockTime())
        # Since mock doesn't actually connect, this will likely be False
        # but the important part is the code runs without error




class TestWifiServiceBusyFlag(unittest.TestCase):
    """Test that connects and scans claim wifi_busy and report it when held."""

    def setUp(self):
        """Set up test fixtures."""
        if sys.platform == "esp32":
            self.skipTest("host unit test: needs the tests directory")
        MockSharedPreferences.reset_all()
        WifiService.access_points = {}
        WifiService.wifi_busy = False
        WifiService.hotspot_enabled = False
        WifiService._needs_hotspot_restore = False

    def tearDown(self):
        """Clean up after test."""
        MockSharedPreferences.reset_all()
        WifiService.access_points = {}
        WifiService.wifi_busy = False
        WifiService.hotspot_enabled = False
        WifiService._needs_hotspot_restore = False

    def _save_networks(self, access_points):
        prefs = MockSharedPreferences("com.micropythonos.system.wifiservice")
        editor = prefs.edit()
        editor.put_dict("access_points", access_points)
        editor.commit()

    def test_attempt_connecting_holds_busy_flag(self):
        """attempt_connecting() claims wifi_busy for the attempt and releases it."""
        mock_network = MockNetwork(connected=False)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        busy_during_connect = []

        def mock_connect(ssid, password):
            busy_during_connect.append(WifiService.is_busy())
            mock_wlan._connected = True

        mock_wlan.connect = mock_connect

        result = WifiService.attempt_connecting(
            "Office", "password", network_module=mock_network, time_module=MockTime()
        )

        self.assertTrue(result)
        self.assertEqual(busy_during_connect, [True])
        self.assertFalse(WifiService.is_busy())

    def test_attempt_connecting_refused_while_busy(self):
        """attempt_connecting() returns None and leaves the radio alone while busy."""
        WifiService.wifi_busy = True
        mock_network = MockNetwork(connected=True)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        calls = []
        mock_wlan.connect = lambda ssid, password: calls.append("connect")
        mock_wlan.disconnect = lambda: calls.append("disconnect")

        result = WifiService.attempt_connecting(
            "Office", "password", network_module=mock_network, time_module=MockTime()
        )

        self.assertIsNone(result)
        self.assertEqual(calls, [])
        self.assertTrue(WifiService.wifi_busy, "Must not release a flag another operation holds")

    def test_attempt_connecting_releases_busy_flag_after_failure(self):
        """attempt_connecting() releases wifi_busy after a timeout and after an error."""
        mock_network = MockNetwork(connected=False)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        mock_wlan.isconnected = lambda: False

        result = WifiService.attempt_connecting(
            "Office", "password", network_module=mock_network, time_module=MockTime()
        )
        self.assertFalse(result)
        self.assertFalse(WifiService.is_busy())

        def raise_error(ssid, password):
            raise Exception("Wifi Internal Error")

        mock_wlan.connect = raise_error

        result = WifiService.attempt_connecting(
            "Office", "password", network_module=mock_network, time_module=MockTime()
        )
        self.assertFalse(result)
        self.assertFalse(WifiService.is_busy())

    def test_auto_connect_does_not_interrupt_attempt_connecting(self):
        """A reconnect tick during a user connect must not scan or reconnect."""
        self._save_networks({"Home": {"password": "home-pass"}})
        mock_network = MockNetwork(connected=False)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        scan_results = [(b"Home", b"", 1, -50, 3, False)]
        events = []

        def mock_scan():
            events.append("scan")
            return scan_results

        def mock_connect(ssid, password):
            events.append("connect " + ssid)
            # ConnectivityManager's reconnect fires while this connect is in flight
            WifiService.auto_connect(network_module=mock_network, time_module=MockTime())
            mock_wlan._connected = True

        mock_wlan.scan = mock_scan
        mock_wlan.connect = mock_connect

        result = WifiService.attempt_connecting(
            "Office", "password", network_module=mock_network, time_module=MockTime()
        )

        self.assertTrue(result)
        self.assertEqual(events, ["connect Office"])
        self.assertFalse(WifiService.is_busy())

    def test_auto_connect_connects_to_saved_network(self):
        """auto_connect() still connects while it holds wifi_busy itself."""
        self._save_networks({"Home": {"password": "home-pass"}})
        mock_network = MockNetwork(connected=False)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        mock_wlan._scan_results = [(b"Home", b"", 1, -50, 3, False)]
        connected_to = []

        def mock_connect(ssid, password):
            connected_to.append(ssid)
            mock_wlan._connected = True

        mock_wlan.connect = mock_connect

        WifiService.auto_connect(network_module=mock_network, time_module=MockTime())

        self.assertEqual(connected_to, ["Home"])
        self.assertFalse(WifiService.is_busy())

    def test_auto_connect_restores_hotspot_after_failed_connect(self):
        """auto_connect() turns a hotspot it switched off back on when it fails."""
        self._save_networks({"Home": {"password": "home-pass"}})
        mock_network = HotspotMockNetwork()
        ap_wlan = mock_network.WLAN(mock_network.AP_IF)
        ap_wlan.active(True)
        WifiService.hotspot_enabled = True
        sta_wlan = mock_network.WLAN(mock_network.STA_IF)
        sta_wlan._scan_results = [(b"Home", b"", 1, -50, 3, False)]
        sta_wlan.isconnected = lambda: False

        WifiService.auto_connect(network_module=mock_network, time_module=MockTime())

        self.assertTrue(ap_wlan.active())
        self.assertTrue(WifiService.hotspot_enabled)
        self.assertFalse(WifiService.is_busy())

    def test_scan_networks_returns_none_while_busy(self):
        """scan_networks() reports busy as None, distinct from an empty scan."""
        WifiService.wifi_busy = True
        mock_network = MockNetwork(connected=False)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        scans = []

        def mock_scan():
            scans.append(True)
            return [(b"Home", b"", 1, -50, 3, False)]

        mock_wlan.scan = mock_scan

        result = WifiService.scan_networks(network_module=mock_network)

        self.assertIsNone(result)
        self.assertEqual(scans, [])
        self.assertTrue(WifiService.wifi_busy, "Must not release a flag another operation holds")

    def test_scan_networks_returns_empty_list_when_nothing_found(self):
        """scan_networks() returns [] when the scan finds no networks."""
        mock_network = MockNetwork(connected=False)
        mock_network.WLAN(mock_network.STA_IF)._scan_results = []

        result = WifiService.scan_networks(network_module=mock_network, time_module=MockTime())

        self.assertEqual(result, [])
        self.assertFalse(WifiService.is_busy())

    def test_scan_networks_holds_busy_flag_while_scanning(self):
        """scan_networks() claims wifi_busy for the scan and releases it."""
        mock_network = MockNetwork(connected=False)
        mock_wlan = mock_network.WLAN(mock_network.STA_IF)
        busy_during_scan = []

        def mock_scan():
            busy_during_scan.append(WifiService.is_busy())
            return [(b"Home", b"", 1, -50, 3, False)]

        mock_wlan.scan = mock_scan

        result = WifiService.scan_networks(network_module=mock_network)

        self.assertEqual(result, ["Home"])
        self.assertEqual(busy_during_scan, [True])
        self.assertFalse(WifiService.is_busy())
