"""Unit tests for mpos.power_manager.PowerManager."""

import os
import unittest

from mpos import BatteryManager, DisplayManager, NotificationManager, PowerManager, SharedPreferences

PREFS_DIR = "prefs/com.micropythonos.settings"
PREFS_FILE = PREFS_DIR + "/config.json"


class FakeDisplayBackend:

    def __init__(self, level=100, mode="levels"):
        self.level = level
        self.mode = mode
        self.calls = []

    def get_backlight(self):
        if self.mode == "missing":
            return -1
        return self.level

    def set_backlight(self, percent):
        self.calls.append(percent)
        if self.mode == "levels":
            self.level = int(percent)
        elif self.mode == "onoff":
            self.level = 1 if percent else 0


class FakePowerBackend:

    def __init__(self, idle_ms=0):
        self.idle_ms = idle_ms
        self.activities = 0

    def get_inactive_time(self):
        return self.idle_ms

    def trigger_activity(self):
        self.idle_ms = 0
        self.activities += 1


class PowerManagerTestCase(unittest.TestCase):

    def setUp(self):
        self._saved_prefs = None
        try:
            with open(PREFS_FILE, "rb") as f:
                self._saved_prefs = f.read()
        except OSError:
            pass
        self._remove_prefs()
        self._saved_display_backend = DisplayManager.backend
        self._saved_power_backend = PowerManager.backend

    def tearDown(self):
        self._remove_prefs()
        if self._saved_prefs is not None:
            with open(PREFS_FILE, "wb") as f:
                f.write(self._saved_prefs)
        DisplayManager.backend = self._saved_display_backend
        PowerManager.backend = self._saved_power_backend
        DisplayManager.init()
        PowerManager.init()

    def _remove_prefs(self):
        try:
            os.remove(PREFS_FILE)
        except OSError:
            pass

    def _write_prefs(self, values):
        self._remove_prefs()
        prefs = SharedPreferences("com.micropythonos.settings")
        editor = prefs.edit()
        for key, value in values.items():
            if isinstance(value, bool):
                editor.put_bool(key, value)
            elif isinstance(value, int):
                editor.put_int(key, value)
            else:
                editor.put_string(key, value)
        editor.commit()

    def _prefs(self):
        return SharedPreferences("com.micropythonos.settings")

    def _init(self, display_backend=None, power_backend=None):
        if display_backend is not None:
            DisplayManager.init(backend=display_backend)
        if power_backend is None:
            power_backend = FakePowerBackend()
        PowerManager.init(backend=power_backend)
        return power_backend


class TestPolicy(PowerManagerTestCase):

    def test_dim_and_off_transitions(self):
        self._write_prefs({"display_brightness": 80})
        display = FakeDisplayBackend(level=80)
        power = self._init(display)
        power.idle_ms = 1000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(display.level, 80)
        power.idle_ms = 30000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_DIM)
        self.assertEqual(display.level, 24)
        power.idle_ms = 45000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_DIM)
        power.idle_ms = 0
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(display.level, 80)
        power.idle_ms = 30000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_DIM)
        power.idle_ms = 60000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)
        self.assertEqual(display.level, 0)
        power.idle_ms = 0
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(display.level, 80)

    def test_active_goes_straight_to_off_when_both_expired(self):
        display = FakeDisplayBackend(level=100)
        power = self._init(display)
        power.idle_ms = 60000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)
        self.assertEqual(display.level, 0)

    def test_dim_is_disabled_when_not_shorter_than_off(self):
        self._write_prefs({"screen_dim_timeout": 60000, "screen_off_timeout": 30000})
        display = FakeDisplayBackend(level=100)
        power = self._init(display)
        self.assertEqual(PowerManager.get_dim_timeout(), 0)
        self.assertEqual(PowerManager.get_off_timeout(), 30000)
        power.idle_ms = 29999
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        power.idle_ms = 30000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)

    def test_equal_dim_and_off_disables_dim(self):
        self._write_prefs({"screen_dim_timeout": 30000, "screen_off_timeout": 30000})
        self._init(FakeDisplayBackend())
        self.assertEqual(PowerManager.get_dim_timeout(), 0)

    def test_off_never_keeps_dim_working(self):
        self._write_prefs({"screen_dim_timeout": 10000, "screen_off_timeout": 0})
        display = FakeDisplayBackend(level=100)
        power = self._init(display)
        power.idle_ms = 10000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_DIM)
        power.idle_ms = 1000000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_DIM)
        power.idle_ms = 0
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)

    def test_dim_never_still_turns_off(self):
        self._write_prefs({"screen_dim_timeout": 0, "screen_off_timeout": 30000})
        display = FakeDisplayBackend(level=100)
        power = self._init(display)
        power.idle_ms = 30000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)

    def test_onoff_board_skips_dim(self):
        self._write_prefs({"screen_dim_timeout": 5000, "screen_off_timeout": 10000})
        display = FakeDisplayBackend(level=1, mode="onoff")
        power = self._init(display)
        power.idle_ms = 5000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(display.level, 1)
        power.idle_ms = 10000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)
        self.assertEqual(display.level, 0)
        power.idle_ms = 0
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(display.level, 1)

    def test_wake_locks_keep_the_screen_active(self):
        display = FakeDisplayBackend(level=100)
        power = self._init(display)
        power.idle_ms = 30000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_DIM)
        PowerManager.acquire_wake_lock("game")
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(display.level, 100)
        power.idle_ms = 999999
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        PowerManager.acquire_wake_lock("app")
        PowerManager.release_wake_lock("game")
        self.assertTrue(PowerManager.has_wake_lock())
        power.idle_ms = 999999
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        PowerManager.release_wake_lock("app")
        self.assertFalse(PowerManager.has_wake_lock())
        power.idle_ms = 60000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)

    def test_wake_lock_acquired_while_off_wakes(self):
        display = FakeDisplayBackend(level=100)
        power = self._init(display)
        power.idle_ms = 60000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)
        PowerManager.acquire_wake_lock("native")
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(display.level, 100)

    def test_usb_display_owner_is_a_normal_wake_lock(self):
        display = FakeDisplayBackend(level=100)
        power = self._init(display)
        PowerManager.acquire_wake_lock("usb_display")
        power.idle_ms = 60000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertTrue(PowerManager.has_wake_lock())
        PowerManager.release_wake_lock("usb_display")
        self.assertFalse(PowerManager.has_wake_lock())

    def test_long_idle_cycles_have_no_memory_of_state(self):
        self._write_prefs({"display_brightness": 80})
        display = FakeDisplayBackend(level=80)
        power = self._init(display)
        for _ in range(100):
            power.idle_ms = 30000
            PowerManager._tick()
            self.assertEqual(display.level, 24)
            power.idle_ms = 60000
            PowerManager._tick()
            self.assertEqual(display.level, 0)
            power.idle_ms = 0
            PowerManager._tick()
            self.assertEqual(display.level, 80)
            self.assertIsInstance(display.level, int)


class TestBrightnessAndSettings(PowerManagerTestCase):

    def test_set_brightness_while_dimmed_wakes_and_applies_new_level(self):
        self._write_prefs({"display_brightness": 80})
        display = FakeDisplayBackend(level=80)
        power = self._init(display)
        power.idle_ms = 30000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_DIM)
        self.assertEqual(display.level, 24)
        DisplayManager.set_brightness(70)
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(DisplayManager.get_brightness(), 70)
        self.assertEqual(display.level, 70)
        self.assertEqual(self._prefs().get_int("display_brightness"), 70)
        self.assertEqual(display.calls.count(70), 1)
        self.assertEqual(power.idle_ms, 0)

    def test_set_brightness_while_off_wakes_and_applies_new_level(self):
        self._write_prefs({"display_brightness": 80})
        display = FakeDisplayBackend(level=80)
        power = self._init(display)
        power.idle_ms = 60000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)
        self.assertEqual(display.level, 0)
        DisplayManager.set_brightness(55)
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(DisplayManager.get_brightness(), 55)
        self.assertEqual(display.level, 55)
        self.assertEqual(self._prefs().get_int("display_brightness"), 55)
        self.assertEqual(display.calls.count(55), 1)

    def test_reload_settings_wakes_and_reclamps(self):
        self._write_prefs({"display_brightness": 80})
        display = FakeDisplayBackend(level=80)
        power = self._init(display)
        power.idle_ms = 60000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)
        self._write_prefs({
            "display_brightness": 80,
            "screen_dim_timeout": 60000,
            "screen_off_timeout": 30000,
        })
        PowerManager.reload_settings()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(PowerManager.get_dim_timeout(), 0)
        self.assertEqual(PowerManager.get_off_timeout(), 30000)
        self.assertEqual(display.level, 80)

    def test_power_init_clears_stale_display_override(self):
        self._write_prefs({"display_brightness": 80})
        display = FakeDisplayBackend(level=80)
        power = self._init(display)
        power.idle_ms = 60000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)
        self.assertEqual(display.level, 0)
        PowerManager.init(backend=power)
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(display.level, 80)

    def test_power_init_without_override_leaves_display_untouched(self):
        self._write_prefs({"display_brightness": 80})
        display = FakeDisplayBackend(level=40)
        DisplayManager.init(backend=display)
        calls = list(display.calls)
        PowerManager.init(backend=FakePowerBackend())
        self.assertEqual(display.calls, calls)
        self.assertEqual(display.level, 80)

    def test_dormant_without_display_control(self):
        display = FakeDisplayBackend(level=100, mode="noop")
        power = self._init(display)
        calls_after_init = list(display.calls)
        power.idle_ms = 999999
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        PowerManager.sleep_now()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        DisplayManager.set_brightness(40)
        self.assertEqual(DisplayManager.get_brightness(), 40)
        self.assertEqual(self._prefs().get_int("display_brightness"), 40)
        self.assertEqual(display.calls, calls_after_init)
        self.assertEqual(display.level, 100)


class TestBatteryAndPowerEvents(PowerManagerTestCase):

    def setUp(self):
        super().setUp()
        from mpos.power_manager import PowerBackend
        self._PowerBackend = PowerBackend
        self._saved_listeners = list(PowerManager._event_listeners)
        self._saved_battery_low_notified = PowerManager._battery_low_notified
        self._saved_charging = BatteryManager.is_charging
        self._saved_usb_present = BatteryManager.is_usb_present
        self._saved_percentage = BatteryManager.get_battery_percentage
        self._saved_notify = NotificationManager.notify
        self._saved_cancel = NotificationManager.cancel
        self._notifications = []
        self._cancelled = []
        NotificationManager.notify = lambda notification: self._notifications.append(notification)
        NotificationManager.cancel = lambda notification_id: self._cancelled.append(notification_id)
        BatteryManager.get_battery_percentage = lambda *args, **kwargs: 4
        PowerManager._event_listeners = []
        PowerManager._battery_low_notified = False

    def tearDown(self):
        PowerManager._event_listeners = self._saved_listeners
        PowerManager._battery_low_notified = self._saved_battery_low_notified
        BatteryManager.is_charging = self._saved_charging
        BatteryManager.is_usb_present = self._saved_usb_present
        BatteryManager.get_battery_percentage = self._saved_percentage
        NotificationManager.notify = self._saved_notify
        NotificationManager.cancel = self._saved_cancel
        super().tearDown()

    def test_default_backend_uses_battery_manager_charge_state(self):
        BatteryManager.is_charging = lambda: True
        BatteryManager.is_usb_present = lambda: False
        backend = self._PowerBackend()
        self.assertTrue(backend.is_charging())
        self.assertFalse(backend.is_usb_present())
        BatteryManager.is_charging = lambda: False
        BatteryManager.is_usb_present = lambda: True
        self.assertFalse(backend.is_charging())
        self.assertTrue(backend.is_usb_present())

    def test_event_listeners_receive_events_and_errors_are_isolated(self):
        seen = []

        def first(name):
            seen.append(("first", name))

        def failing(name):
            raise RuntimeError("listener failed")

        def second(name):
            seen.append(("second", name))

        PowerManager.add_event_listener(first)
        PowerManager.add_event_listener(failing)
        PowerManager.add_event_listener(second)
        PowerManager.add_event_listener(first)
        PowerManager._emit(PowerManager.EVENT_CHARGER_INSERTED)
        self.assertEqual(seen, [("first", "charger_inserted"), ("second", "charger_inserted")])
        PowerManager.remove_event_listener(first)
        PowerManager._emit(PowerManager.EVENT_CHARGER_REMOVED)
        self.assertEqual(seen[-1], ("second", "charger_removed"))

    def test_battery_low_notifies_once_per_crossing(self):
        self._init(FakeDisplayBackend(level=100))
        PowerManager._emit(PowerManager.EVENT_BATTERY_LOW)
        PowerManager._emit(PowerManager.EVENT_BATTERY_LOW)
        self.assertEqual(len(self._notifications), 1)
        notification = self._notifications[0]
        self.assertEqual(notification.notification_id, PowerManager.LOW_BATTERY_NOTIFICATION_ID)
        self.assertEqual(notification.title, "Battery low")
        self.assertEqual(notification.priority, notification.PRIORITY_HIGH)

        BatteryManager.get_battery_percentage = lambda *args, **kwargs: 50
        PowerManager._tick(0)
        self.assertEqual(self._cancelled, [PowerManager.LOW_BATTERY_NOTIFICATION_ID])
        self.assertFalse(PowerManager._battery_low_notified)

        BatteryManager.get_battery_percentage = lambda *args, **kwargs: 4
        PowerManager._emit(PowerManager.EVENT_BATTERY_LOW)
        self.assertEqual(len(self._notifications), 2)

    def test_battery_low_above_threshold_does_not_notify(self):
        self._init(FakeDisplayBackend(level=100))
        BatteryManager.get_battery_percentage = lambda *args, **kwargs: 20
        PowerManager._emit(PowerManager.EVENT_BATTERY_LOW)
        self.assertEqual(self._notifications, [])
        self.assertFalse(PowerManager._battery_low_notified)


class TestWakeSourcesAndCause(PowerManagerTestCase):

    def setUp(self):
        super().setUp()
        self._saved_sources = list(PowerManager._wake_sources)
        self._saved_enabled = (
            set(PowerManager._enabled_wake_sources)
            if PowerManager._enabled_wake_sources is not None
            else None
        )
        PowerManager.clear_wake_sources()

    def tearDown(self):
        PowerManager._wake_sources = self._saved_sources
        PowerManager._enabled_wake_sources = self._saved_enabled
        super().tearDown()

    def test_register_and_list_wake_sources_alphabetically(self):
        self.assertEqual(PowerManager.get_available_wake_sources(), [])
        PowerManager.register_wake_source(PowerManager.WAKE_WRIST_RAISE, "Wrist raise", default=False)
        PowerManager.register_wake_source(PowerManager.WAKE_POWER_BUTTON, "Power button", default=True)
        PowerManager.register_wake_source(PowerManager.WAKE_TOUCH, "Touch", default=True)
        self.assertEqual(
            PowerManager.get_available_wake_sources(),
            [
                ("Power button", "power_button"),
                ("Touch", "touch"),
                ("Wrist raise", "wrist_raise"),
            ],
        )
        self.assertEqual(PowerManager.default_wake_sources_pref(), "power_button,touch")

    def test_wake_sources_persist_and_reload(self):
        PowerManager.register_wake_source(PowerManager.WAKE_POWER_BUTTON, "Power button", default=True)
        PowerManager.register_wake_source(PowerManager.WAKE_TOUCH, "Touch", default=True)
        PowerManager.register_wake_source(PowerManager.WAKE_WRIST_RAISE, "Wrist raise", default=False)
        self._init(FakeDisplayBackend(level=100))
        self.assertEqual(PowerManager.get_enabled_wake_sources(), {"power_button", "touch"})
        self.assertTrue(PowerManager.is_wake_source_enabled(PowerManager.WAKE_TOUCH))
        self.assertFalse(PowerManager.is_wake_source_enabled(PowerManager.WAKE_WRIST_RAISE))

        self._write_prefs({PowerManager.WAKE_SOURCES_KEY: "power_button,wrist_raise"})
        PowerManager.reload_settings()
        self.assertEqual(PowerManager.get_enabled_wake_sources(), {"power_button", "wrist_raise"})
        self.assertFalse(PowerManager.is_wake_source_enabled(PowerManager.WAKE_TOUCH))
        self.assertTrue(PowerManager.is_wake_source_enabled(PowerManager.WAKE_WRIST_RAISE))

        self._write_prefs({PowerManager.WAKE_SOURCES_KEY: ""})
        PowerManager.reload_settings()
        self.assertEqual(PowerManager.get_enabled_wake_sources(), set())
        self.assertTrue(PowerManager.is_wake_source_enabled(PowerManager.WAKE_TOUCH))

    def test_unregistered_source_defaults_to_enabled(self):
        self._init(FakeDisplayBackend(level=100))
        self.assertTrue(PowerManager.is_wake_source_enabled(PowerManager.WAKE_TOUCH))

    def test_wrist_raise_wakes_only_on_down_to_face_up_transition(self):
        PowerManager.register_wake_source(PowerManager.WAKE_WRIST_RAISE, "Wrist raise", default=True)
        self._init(FakeDisplayBackend(level=100))
        PowerManager.sleep_now()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)

        # Resting flat face-up does not falsely wake.
        self.assertFalse(PowerManager._check_wrist_raise((0.0, 0.0, 9.8)))
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)

        # Lowering wrist marks wrist down, still off.
        self.assertFalse(PowerManager._check_wrist_raise((9.5, 0.5, 1.0)))
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)

        # Raising wrist face-up wakes the screen.
        self.assertTrue(PowerManager._check_wrist_raise((0.5, -0.5, 9.6)))
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)

    def test_wrist_raise_ignored_when_disabled(self):
        PowerManager.register_wake_source(PowerManager.WAKE_WRIST_RAISE, "Wrist raise", default=False)
        self._init(FakeDisplayBackend(level=100))
        PowerManager.sleep_now()
        self.assertFalse(PowerManager._check_wrist_raise((9.5, 0.0, 1.0)))
        self.assertFalse(PowerManager._check_wrist_raise((0.0, 0.0, 9.8)))
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)

    def test_wake_cause_reporting(self):
        import sys
        from mpos.testing.mocks import create_mock_module
        saved_sys = sys.modules.get("sys")
        saved_machine = sys.modules.get("machine")
        try:
            sys.modules["sys"] = create_mock_module("sys", platform="linux", modules=sys.modules)
            self.assertFalse(PowerManager.woke_from_deep_sleep())
            self.assertEqual(PowerManager.get_wake_cause(), PowerManager.WAKE_CAUSE_NONE)

            fake_machine = create_mock_module(
                "machine",
                DEEPSLEEP_RESET=4,
                TIMER_WAKE=4,
                EXT0_WAKE=2,
                EXT1_WAKE=3,
                PIN_WAKE=2,
                TOUCHPAD_WAKE=5,
                ULP_WAKE=6,
                reset_cause=lambda: 4,
                wake_reason=lambda: 2,
            )
            sys.modules["sys"] = create_mock_module("sys", platform="esp32", modules=sys.modules)
            sys.modules["machine"] = fake_machine
            self.assertTrue(PowerManager.woke_from_deep_sleep())
            self.assertEqual(PowerManager.get_wake_cause(), PowerManager.WAKE_CAUSE_PIN)

            fake_machine.wake_reason = lambda: 4
            self.assertEqual(PowerManager.get_wake_cause(), PowerManager.WAKE_CAUSE_TIMER)

            fake_machine.reset_cause = lambda: 1
            self.assertFalse(PowerManager.woke_from_deep_sleep())
            self.assertEqual(PowerManager.get_wake_cause(), PowerManager.WAKE_CAUSE_NONE)
        finally:
            if saved_sys is not None:
                sys.modules["sys"] = saved_sys
            else:
                sys.modules.pop("sys", None)
            if saved_machine is not None:
                sys.modules["machine"] = saved_machine
            else:
                sys.modules.pop("machine", None)

    def test_fast_wake_app_only_on_deep_sleep_with_configured_app(self):
        import sys
        from mpos.testing.mocks import create_mock_module

        class Prefs:
            def __init__(self, value):
                self.value = value

            def get_string(self, key, default=None):
                return self.value if key == "auto_start_app" else default

        saved_sys = sys.modules.get("sys")
        saved_machine = sys.modules.get("machine")
        fake_machine = create_mock_module(
            "machine",
            DEEPSLEEP_RESET=4,
            reset_cause=lambda: 4,
        )
        try:
            sys.modules["sys"] = create_mock_module("sys", platform="esp32", modules=sys.modules)
            sys.modules["machine"] = fake_machine
            self.assertEqual(
                PowerManager.get_fast_wake_app(Prefs("com.quasikili.quasi_clock")),
                "com.quasikili.quasi_clock",
            )
            self.assertIsNone(PowerManager.get_fast_wake_app(Prefs(None)))
            self.assertIsNone(PowerManager.get_fast_wake_app(Prefs("")))
            self.assertIsNone(PowerManager.get_fast_wake_app(Prefs("com.micropythonos.howto")))

            fake_machine.reset_cause = lambda: 1
            self.assertIsNone(
                PowerManager.get_fast_wake_app(Prefs("com.quasikili.quasi_clock"))
            )
        finally:
            if saved_sys is not None:
                sys.modules["sys"] = saved_sys
            else:
                sys.modules.pop("sys", None)
            if saved_machine is not None:
                sys.modules["machine"] = saved_machine
            else:
                sys.modules.pop("machine", None)


if __name__ == "__main__":
    unittest.main()
