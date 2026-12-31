"""Tests for ConnectivityManager WiFi auto-reconnection.

Tests the reconnection logic added to handle the scenario where WiFi
is unavailable at boot (e.g. router off overnight) and comes back later.
"""
import unittest
import sys

# Add parent directory to path for shared mocks
sys.path.insert(0, "../tests")

from mpos.testing.mocks import make_machine_timer_module, make_usocket_module
from network_test_helper import MockNetwork, MockTimer, MockTime, MockRequests, MockSocket

# Mocks for machine/socket/threads/WifiService. Installed for this module's
# tests only: on a device the whole suite runs in one interpreter, and a
# module-level `sys.modules["_thread"] = MockThreadModule` would leave every
# later test without the real _thread (About and AppStore then fail with
# "'MockThreadModule' object has no attribute 'get_ident'").
_thread_calls = []

class MockThreadModule:
    @staticmethod
    def start_new_thread(fn, args):
        _thread_calls.append((fn, args))
        fn()  # reconnect_thread takes no args

    @staticmethod
    def stack_size(s=0):
        return 0

_auto_connect_calls = []

class MockWifiService:
    _AUTO_CONNECT_BUSY = object()
    auto_connect_result = None
    hotspot_enabled = False
    wifi_busy = False

    @staticmethod
    def auto_connect(network_module=None, time_module=None):
        _auto_connect_calls.append(True)
        return MockWifiService.auto_connect_result

_MOCKED_MODULES = ("machine", "network", "usocket", "requests", "_thread",
                   "mpos.net.wifi_service")
_saved_modules = {}


def _install_mocks():
    for name in _MOCKED_MODULES:
        _saved_modules[name] = sys.modules.get(name)
    sys.modules["machine"] = make_machine_timer_module(MockTimer)
    sys.modules["usocket"] = make_usocket_module(MockSocket)
    sys.modules["requests"] = MockRequests()
    sys.modules["_thread"] = MockThreadModule
    sys.modules["mpos.net.wifi_service"] = type(
        "module", (), {"WifiService": MockWifiService})()


def _restore_mocks():
    for name in _MOCKED_MODULES:
        original = _saved_modules.get(name)
        if original is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = original
    # fresh_cm_import() caches a ConnectivityManager built against the mock
    # WifiService; drop it so the next test imports the real one.
    sys.modules.pop("mpos.net.connectivity_manager", None)


def fresh_cm_import(mock_network):
    """Helper: inject mock network and get a fresh ConnectivityManager class."""
    sys.modules['network'] = mock_network
    mod_key = 'mpos.net.connectivity_manager'
    if mod_key in sys.modules:
        del sys.modules[mod_key]
    from mpos.net.connectivity_manager import ConnectivityManager
    # Force HAS_NETWORK_MODULE in case the re-import didn't pick up the new mock
    import mpos.net.connectivity_manager as cm_mod
    cm_mod.HAS_NETWORK_MODULE = True
    ConnectivityManager._instance = None
    return ConnectivityManager


class TestReconnectOfflineCounter(unittest.TestCase):
    """Test that offline checks are counted correctly."""

    def setUp(self):
        _install_mocks()
        self.mock_network = MockNetwork(connected=False)
        MockTimer.reset_all()
        _auto_connect_calls.clear()
        _thread_calls.clear()
        MockWifiService.wifi_busy = False
        self.ConnectivityManager = fresh_cm_import(self.mock_network)

    def tearDown(self):
        _restore_mocks()
        self.ConnectivityManager._instance = None
        MockTimer.reset_all()

    def test_offline_counter_increments(self):
        """Test that offline checks increment the counter."""
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)

        for i in range(5):
            timer.callback(timer)

        # Init check + 5 timer checks = 6 offline checks
        self.assertTrue(cm._offline_checks > 0)

    def test_offline_counter_resets_on_connect(self):
        """Test that counter resets when WiFi reconnects."""
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)

        for i in range(5):
            timer.callback(timer)
        self.assertTrue(cm._offline_checks > 0)

        # WiFi comes back
        self.mock_network.set_connected(True)
        timer.callback(timer)

        self.assertEqual(cm._offline_checks, 0)

    def test_no_counter_when_online(self):
        """Test that counter stays at 0 while online."""
        self.mock_network.set_connected(True)
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)

        for i in range(10):
            timer.callback(timer)

        self.assertEqual(cm._offline_checks, 0)


class TestReconnectTrigger(unittest.TestCase):
    """Test that reconnection is triggered at the right time."""

    def setUp(self):
        _install_mocks()
        self.mock_network = MockNetwork(connected=False)
        MockTimer.reset_all()
        _auto_connect_calls.clear()
        _thread_calls.clear()
        MockWifiService.wifi_busy = False
        self.ConnectivityManager = fresh_cm_import(self.mock_network)

    def tearDown(self):
        _restore_mocks()
        self.ConnectivityManager._instance = None
        MockTimer.reset_all()

    def test_boot_retries_without_an_app_opening_the_manager(self):
        from mpos.app.system_services import WifiBootService
        WifiBootService().onStart(None)
        self.assertEqual(len(_auto_connect_calls), 1)
        timer = MockTimer.get_timer(1)
        self.assertIsNotNone(timer)
        for _ in range(3):
            timer.callback(timer)
        self.assertEqual(len(_auto_connect_calls), 2)

    def test_one_early_retry_per_outage_then_normal_interval(self):
        self.mock_network.set_connected(True)
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)
        for _ in range(2):
            _auto_connect_calls.clear()
            self.mock_network.set_connected(False)
            for _ in range(3):
                timer.callback(timer)
            self.assertEqual(len(_auto_connect_calls), 0)
            timer.callback(timer)
            self.assertEqual(len(_auto_connect_calls), 1)
            for _ in range(cm._RECONNECT_INTERVAL - 1):
                timer.callback(timer)
            self.assertEqual(len(_auto_connect_calls), 1)
            timer.callback(timer)
            self.assertEqual(len(_auto_connect_calls), 2)
            self.mock_network.set_connected(True)
            timer.callback(timer)

    def test_busy_radio_defers_retry_until_next_free_check(self):
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)
        MockWifiService.wifi_busy = True
        for _ in range(cm._RECONNECT_INTERVAL):
            timer.callback(timer)
        self.assertEqual(len(_auto_connect_calls), 0)
        MockWifiService.wifi_busy = False
        timer.callback(timer)
        self.assertEqual(len(_auto_connect_calls), 1)

    def test_radio_claimed_after_worker_dispatch(self):
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)
        MockWifiService.auto_connect_result = MockWifiService._AUTO_CONNECT_BUSY
        try:
            for _ in range(3):
                timer.callback(timer)
            self.assertEqual(len(_auto_connect_calls), 1)
        finally:
            MockWifiService.auto_connect_result = None
        timer.callback(timer)
        self.assertEqual(len(_auto_connect_calls), 2)
        timer.callback(timer)
        self.assertEqual(len(_auto_connect_calls), 2)
        self.assertFalse(cm._reconnect_in_progress)

    def test_manual_retry_during_scan_does_not_wait_for_backoff(self):
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)
        self.assertTrue(cm.request_reconnect())
        self.assertEqual(len(_auto_connect_calls), 1)
        MockWifiService.wifi_busy = True
        cm.request_reconnect()
        self.assertEqual(len(_auto_connect_calls), 1)
        MockWifiService.wifi_busy = False
        timer.callback(timer)
        self.assertEqual(len(_auto_connect_calls), 2)
        timer.callback(timer)
        self.assertEqual(len(_auto_connect_calls), 2)

    def test_hotspot_stays_active(self):
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)
        MockWifiService.hotspot_enabled = True
        try:
            for _ in range(cm._RECONNECT_INTERVAL):
                timer.callback(timer)
            self.assertEqual(len(_auto_connect_calls), 0)
        finally:
            MockWifiService.hotspot_enabled = False

    def test_reconnect_triggers_at_interval(self):
        """Test that auto_connect is called after RECONNECT_INTERVAL offline checks."""
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)
        _auto_connect_calls.clear()

        # Init already did 1 offline check, so we need RECONNECT_INTERVAL - 1 more
        for i in range(cm._RECONNECT_INTERVAL - 1):
            timer.callback(timer)

        self.assertEqual(len(_auto_connect_calls), 1)

    def test_reconnect_triggers_periodically(self):
        """Test that reconnection repeats at each interval."""
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)
        _auto_connect_calls.clear()

        # Run through two full intervals (minus the init check)
        for i in range(cm._RECONNECT_INTERVAL * 2 - 1):
            timer.callback(timer)

        self.assertEqual(len(_auto_connect_calls), 2)

    def test_no_reconnect_when_online(self):
        """Test that reconnection is not attempted while online."""
        self.mock_network.set_connected(True)
        self.ConnectivityManager._instance = None
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)
        _auto_connect_calls.clear()

        for i in range(cm._RECONNECT_INTERVAL * 3):
            timer.callback(timer)

        self.assertEqual(len(_auto_connect_calls), 0)

    def test_no_reconnect_when_wifi_busy(self):
        """Test that reconnection is skipped when WiFi is busy."""
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)
        _auto_connect_calls.clear()

        MockWifiService.wifi_busy = True

        for i in range(cm._RECONNECT_INTERVAL * 2):
            timer.callback(timer)

        self.assertEqual(len(_auto_connect_calls), 0)

    def test_no_overlapping_reconnects(self):
        """Test that a reconnect is not started if one is already in progress."""
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)
        _auto_connect_calls.clear()

        cm._reconnect_in_progress = True

        for i in range(cm._RECONNECT_INTERVAL * 2):
            timer.callback(timer)

        self.assertEqual(len(_auto_connect_calls), 0)

    def test_reconnect_clears_in_progress_flag(self):
        """Test that _reconnect_in_progress is cleared after reconnect."""
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)

        for i in range(cm._RECONNECT_INTERVAL - 1):
            timer.callback(timer)

        # Mock runs synchronously, so flag should be cleared
        self.assertFalse(cm._reconnect_in_progress)


class TestReconnectDesktopMode(unittest.TestCase):
    """Test that reconnection is not attempted on desktop."""

    def setUp(self):
        _install_mocks()
        if 'network' in sys.modules:
            del sys.modules['network']
        if 'mpos.net.connectivity_manager' in sys.modules:
            del sys.modules['mpos.net.connectivity_manager']

        import mpos.net.connectivity_manager as cm_mod
        cm_mod.HAS_NETWORK_MODULE = False
        self.ConnectivityManager = cm_mod.ConnectivityManager
        self.ConnectivityManager._instance = None
        MockTimer.reset_all()
        _auto_connect_calls.clear()

    def tearDown(self):
        _restore_mocks()
        self.ConnectivityManager._instance = None
        MockTimer.reset_all()

    def test_boot_does_not_start_a_desktop_monitor(self):
        from mpos.app.system_services import WifiBootService
        WifiBootService().onStart(None)
        self.assertIsNone(MockTimer.get_timer(1))

    def test_no_reconnect_on_desktop(self):
        """Test that desktop mode never triggers reconnect."""
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)
        _auto_connect_calls.clear()

        for i in range(100):
            timer.callback(timer)

        self.assertEqual(len(_auto_connect_calls), 0)


class TestReconnectRouterScenario(unittest.TestCase):
    """Integration test: router off overnight, back on in the morning."""

    def setUp(self):
        _install_mocks()
        self.mock_network = MockNetwork(connected=False)
        MockTimer.reset_all()
        _auto_connect_calls.clear()
        _thread_calls.clear()
        MockWifiService.wifi_busy = False
        self.ConnectivityManager = fresh_cm_import(self.mock_network)

    def tearDown(self):
        _restore_mocks()
        self.ConnectivityManager._instance = None
        MockTimer.reset_all()

    def test_router_off_at_boot_then_on(self):
        """Simulate: device boots with router off, router comes on later."""
        cm = self.ConnectivityManager()
        timer = MockTimer.get_timer(1)
        _auto_connect_calls.clear()

        notifications = []
        cm.register_callback(lambda online: notifications.append(online))

        self.assertFalse(cm.is_online())

        # Run checks until reconnect triggers (init already did 1)
        for i in range(cm._RECONNECT_INTERVAL - 1):
            timer.callback(timer)

        self.assertEqual(len(_auto_connect_calls), 1)

        # Router comes back — WiFi reconnects
        self.mock_network.set_connected(True)
        timer.callback(timer)

        self.assertTrue(cm.is_online())
        self.assertTrue(True in notifications)
        self.assertEqual(cm._offline_checks, 0)
