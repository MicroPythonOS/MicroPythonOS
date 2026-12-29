"""Unit tests for mpos.power_manager.PowerManager."""

import os
import unittest

from mpos import DisplayManager, PowerManager, SharedPreferences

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


if __name__ == "__main__":
    unittest.main()
