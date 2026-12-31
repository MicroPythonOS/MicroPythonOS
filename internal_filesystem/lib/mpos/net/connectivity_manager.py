# connectivity.py — Universal ConnectivityManager for MicroPythonOS
# Works on ESP32, ESP8266, Unix/Desktop, and anything else

import logging
import time

logger = logging.getLogger(__name__)

try:
    import network  # noqa: F401
    HAS_NETWORK_MODULE = True
except ImportError:
    HAS_NETWORK_MODULE = False

class ConnectivityManager:
    _instance = None
    _FIRST_RECONNECT_CHECK = 4

    def __init__(self):
        if ConnectivityManager._instance:
            return
        ConnectivityManager._instance = self

        self.can_check_network = HAS_NETWORK_MODULE

        if self.can_check_network:
            self.wlan = network.WLAN(network.STA_IF)
        else:
            self.wlan = None

        self.is_connected = False      # Local network (Wi-Fi/AP) connected
        self._is_online = False         # Real internet reachability
        self.callbacks = []
        self._reconnect_in_progress = False
        self._offline_checks = 0       # Count consecutive offline checks
        self._next_reconnect_check = self._FIRST_RECONNECT_CHECK
        self._RECONNECT_INTERVAL = 38  # Attempt reconnect every 38 checks (~5 minutes at 8s interval)

        if not self.can_check_network:
            self.is_connected = True # If there's no way to check, then assume we're always "connected" and online

        # Start periodic validation timer (only on real embedded targets)
        from machine import Timer # Import Timer lazily to allow test mocks to be set up first
        self._check_timer = Timer(1) # 0 is already taken by task_handler.py
        self._check_timer.init(period=8000, mode=Timer.PERIODIC, callback=self._periodic_check_connected)

        self._periodic_check_connected(notify=False)

    @classmethod
    def get(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def register_callback(self, callback):
        if callback not in self.callbacks:
            self.callbacks.append(callback)

    def unregister_callback(self, callback):
        self.callbacks = [cb for cb in self.callbacks if cb != callback]

    def _notify(self, now_online):
        for cb in self.callbacks:
            try:
                cb(now_online)
            except Exception as e:
                logger.error("Callback error: %s", e)

    def _periodic_check_connected(self, notify=True):
        was_online = self._is_online
        if not self.can_check_network:
            self._is_online = True
        else:
            if self.wlan.isconnected():
                self._is_online = True
                self._offline_checks = 0
                self._next_reconnect_check = self._FIRST_RECONNECT_CHECK
            else:
                self._is_online = False
                self._offline_checks += 1
                # Periodically attempt to reconnect WiFi
                if self._offline_checks >= self._next_reconnect_check and not self._reconnect_in_progress:
                    self._attempt_reconnect()

        if self._is_online != was_online:
            status = "ONLINE" if self._is_online else "OFFLINE"
            if __debug__: logger.debug("Internet => %s", status)
            if notify:
                self._notify(self._is_online)

    def _attempt_reconnect(self):
        """Attempt to reconnect WiFi in a background thread."""
        try:
            from .wifi_service import WifiService
            if WifiService.wifi_busy or WifiService.hotspot_enabled:
                return
            self._reconnect_in_progress = True
            if __debug__: logger.debug("WiFi offline for ~%ss, attempting reconnect...", self._offline_checks * 8)
            import _thread
            def reconnect_thread():
                try:
                    if not self.wlan.isconnected():
                        self._next_reconnect_check = self._offline_checks + self._RECONNECT_INTERVAL
                        if WifiService.auto_connect() is WifiService._AUTO_CONNECT_BUSY:
                            self._next_reconnect_check = self._offline_checks
                finally:
                    self._reconnect_in_progress = False
            _thread.start_new_thread(reconnect_thread, ())
        except Exception as e:
            logger.error("Reconnect failed: %s", e)
            self._reconnect_in_progress = False

    def request_reconnect(self):
        """Try to rejoin a saved network now, from a background thread.

        Returns True when a reconnect attempt was started (or one is already
        running), False when the link is already up or there is nothing to
        drive (desktop).
        """
        if not self.can_check_network or self.wlan.isconnected():
            return False
        if not self._reconnect_in_progress:
            self._next_reconnect_check = self._offline_checks
            self._attempt_reconnect()
        return True

    # === Public Android-like API ===
    def is_online(self):
        """True when the device has a live network link.

        Read from the driver on every call instead of returning the last
        8-second timer sample. Callers use this to decide whether to start an
        install or a download, and a stale False left over from a brief drop
        (or from before the interface came up) refused them with an "offline"
        error while the link was already back. The periodic timer still tracks
        the transitions and drives the callbacks.
        """
        if not self.can_check_network:
            return self._is_online
        try:
            return bool(self.wlan.isconnected())
        except Exception:
            return self._is_online

    def is_wifi_connected(self):
        """True when the station has a live link (associated with an AP).

        This is the link state, not internet reachability: an AP with no
        upstream still reports connected. It is read from the driver on every
        call, so it never lags behind the periodic check.
        """
        if not self.can_check_network:
            return True
        try:
            return bool(self.wlan.isconnected())
        except Exception:
            return False

    def wait_until_online(self, timeout=60):
         if not self.can_check_network:
             return True
         start = time.time()
         while time.time() - start < timeout:
             if self.is_online():
                 return True
             time.sleep(1)
         return False


# ============================================================================
# Class method delegation (at module level)
# ============================================================================

_original_methods = {}
_methods_to_delegate = [
    'is_online', 'is_wifi_connected', 'wait_until_online',
    'register_callback', 'unregister_callback'
]

for method_name in _methods_to_delegate:
    _original_methods[method_name] = getattr(ConnectivityManager, method_name)

def _make_class_method(method_name):
    """Create a class method that delegates to the singleton instance."""
    original_method = _original_methods[method_name]

    @classmethod
    def class_method(cls, *args, **kwargs):
        instance = cls.get()
        return original_method(instance, *args, **kwargs)

    return class_method

for method_name in _methods_to_delegate:
    setattr(ConnectivityManager, method_name, _make_class_method(method_name))
