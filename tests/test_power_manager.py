"""Unit tests for mpos.power_manager.PowerManager."""

import os
import unittest

from mpos import PowerManager, SharedPreferences

PREFS_DIR = "prefs/com.micropythonos.settings"
PREFS_FILE = PREFS_DIR + "/config.json"


class FakeBackend:

    def __init__(self, level=100, mode="levels"):
        self.level = level
        self.mode = mode
        self.calls = []
        self.idle_ms = 0
        self.activities = 0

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

    def tearDown(self):
        self._remove_prefs()
        if self._saved_prefs is not None:
            os.makedirs(PREFS_DIR, exist_ok=True)
            with open(PREFS_FILE, "wb") as f:
                f.write(self._saved_prefs)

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


class TestDetection(PowerManagerTestCase):

    def test_probes_levels_and_applies_saved_brightness(self):
        self._write_prefs({"display_brightness": 80})
        backend = FakeBackend(level=40)
        PowerManager.init(backend=backend)
        self.assertTrue(PowerManager.has_display_control())
        self.assertTrue(PowerManager.has_levels())
        self.assertEqual(backend.level, 80)
        self.assertEqual(backend.calls, [30, 40, 80])

    def test_applies_default_brightness_when_not_saved(self):
        backend = FakeBackend(level=30)
        PowerManager.init(backend=backend)
        self.assertEqual(backend.level, 100)
        self.assertEqual(backend.calls, [30, 30, 100])

    def test_onoff_pin_has_control_but_no_levels(self):
        backend = FakeBackend(level=1, mode="onoff")
        PowerManager.init(backend=backend)
        self.assertTrue(PowerManager.has_display_control())
        self.assertFalse(PowerManager.has_levels())

    def test_noop_display_has_no_control(self):
        backend = FakeBackend(level=100, mode="noop")
        PowerManager.init(backend=backend)
        self.assertFalse(PowerManager.has_display_control())
        self.assertFalse(PowerManager.has_levels())

    def test_missing_display_skips_probe(self):
        backend = FakeBackend(level=-1, mode="missing")
        PowerManager.init(backend=backend)
        self.assertFalse(PowerManager.has_display_control())
        self.assertFalse(PowerManager.has_levels())
        self.assertEqual(backend.calls, [])

    def test_backend_can_declare_levels(self):
        class DeclaringBackend(FakeBackend):
            def supports_levels(self):
                return False

        backend = DeclaringBackend(level=100)
        PowerManager.init(backend=backend)
        self.assertTrue(PowerManager.has_display_control())
        self.assertFalse(PowerManager.has_levels())


class TestPolicy(PowerManagerTestCase):

    def test_dim_and_off_transitions(self):
        self._write_prefs({"display_brightness": 80})
        backend = FakeBackend(level=80)
        PowerManager.init(backend=backend)
        backend.idle_ms = 1000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(backend.level, 80)
        backend.idle_ms = 30000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_DIM)
        self.assertEqual(backend.level, 24)
        backend.idle_ms = 45000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_DIM)
        backend.idle_ms = 0
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(backend.level, 80)
        backend.idle_ms = 30000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_DIM)
        backend.idle_ms = 60000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)
        self.assertEqual(backend.level, 0)
        backend.idle_ms = 0
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(backend.level, 80)

    def test_active_goes_straight_to_off_when_both_expired(self):
        backend = FakeBackend(level=100)
        PowerManager.init(backend=backend)
        backend.idle_ms = 60000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)
        self.assertEqual(backend.level, 0)

    def test_dim_is_disabled_when_not_shorter_than_off(self):
        self._write_prefs({"screen_dim_timeout": 60000, "screen_off_timeout": 30000})
        backend = FakeBackend(level=100)
        PowerManager.init(backend=backend)
        self.assertEqual(PowerManager.get_dim_timeout(), 0)
        self.assertEqual(PowerManager.get_off_timeout(), 30000)
        backend.idle_ms = 29999
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        backend.idle_ms = 30000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)

    def test_equal_dim_and_off_disables_dim(self):
        self._write_prefs({"screen_dim_timeout": 30000, "screen_off_timeout": 30000})
        PowerManager.init(backend=FakeBackend())
        self.assertEqual(PowerManager.get_dim_timeout(), 0)

    def test_off_never_keeps_dim_working(self):
        self._write_prefs({"screen_dim_timeout": 10000, "screen_off_timeout": 0})
        backend = FakeBackend(level=100)
        PowerManager.init(backend=backend)
        backend.idle_ms = 10000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_DIM)
        backend.idle_ms = 1000000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_DIM)
        backend.idle_ms = 0
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)

    def test_dim_never_still_turns_off(self):
        self._write_prefs({"screen_dim_timeout": 0, "screen_off_timeout": 30000})
        backend = FakeBackend(level=100)
        PowerManager.init(backend=backend)
        backend.idle_ms = 30000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)

    def test_onoff_board_skips_dim(self):
        self._write_prefs({"screen_dim_timeout": 5000, "screen_off_timeout": 10000})
        backend = FakeBackend(level=1, mode="onoff")
        PowerManager.init(backend=backend)
        backend.idle_ms = 5000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(backend.level, 1)
        backend.idle_ms = 10000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)
        self.assertEqual(backend.level, 0)
        backend.idle_ms = 0
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(backend.level, 1)

    def test_wake_locks_keep_the_screen_active(self):
        backend = FakeBackend(level=100)
        PowerManager.init(backend=backend)
        backend.idle_ms = 30000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_DIM)
        PowerManager.acquire_wake_lock("game")
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(backend.level, 100)
        backend.idle_ms = 999999
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        PowerManager.acquire_wake_lock("app")
        PowerManager.release_wake_lock("game")
        self.assertTrue(PowerManager.has_wake_lock())
        backend.idle_ms = 999999
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        PowerManager.release_wake_lock("app")
        self.assertFalse(PowerManager.has_wake_lock())
        backend.idle_ms = 60000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)

    def test_wake_lock_acquired_while_off_wakes(self):
        backend = FakeBackend(level=100)
        PowerManager.init(backend=backend)
        backend.idle_ms = 60000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)
        PowerManager.acquire_wake_lock("native")
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(backend.level, 100)

    def test_long_idle_cycles_have_no_memory_of_state(self):
        self._write_prefs({"display_brightness": 80})
        backend = FakeBackend(level=80)
        PowerManager.init(backend=backend)
        for _ in range(100):
            backend.idle_ms = 30000
            PowerManager._tick()
            self.assertEqual(backend.level, 24)
            backend.idle_ms = 60000
            PowerManager._tick()
            self.assertEqual(backend.level, 0)
            backend.idle_ms = 0
            PowerManager._tick()
            self.assertEqual(backend.level, 80)
            self.assertIsInstance(backend.level, int)


class TestBrightnessAndSettings(PowerManagerTestCase):

    def test_reads_existing_string_brightness_key(self):
        self._write_prefs({"display_brightness": "70"})
        backend = FakeBackend(level=70)
        PowerManager.init(backend=backend)
        self.assertEqual(PowerManager.get_user_brightness(), 70)
        self.assertEqual(backend.level, 70)

    def test_set_user_brightness_persists_and_applies(self):
        backend = FakeBackend(level=100)
        PowerManager.init(backend=backend)
        PowerManager.set_user_brightness("55")
        self.assertEqual(PowerManager.get_user_brightness(), 55)
        self.assertEqual(backend.level, 55)
        self.assertEqual(self._prefs().get_int("display_brightness"), 55)
        backend.idle_ms = 30000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_DIM)
        PowerManager.set_user_brightness(70)
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(backend.level, 70)
        self.assertEqual(self._prefs().get_int("display_brightness"), 70)

    def test_set_user_brightness_clamps(self):
        PowerManager.init(backend=FakeBackend())
        PowerManager.set_user_brightness(200)
        self.assertEqual(PowerManager.get_user_brightness(), 100)
        PowerManager.set_user_brightness(-5)
        self.assertEqual(PowerManager.get_user_brightness(), 0)

    def test_reload_settings_wakes_and_reclamps(self):
        backend = FakeBackend(level=100)
        PowerManager.init(backend=backend)
        backend.idle_ms = 60000
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)
        self._write_prefs({"screen_dim_timeout": 60000, "screen_off_timeout": 30000})
        PowerManager.reload_settings()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(PowerManager.get_dim_timeout(), 0)
        self.assertEqual(PowerManager.get_off_timeout(), 30000)

    def test_dormant_without_display_control(self):
        backend = FakeBackend(level=100, mode="noop")
        PowerManager.init(backend=backend)
        calls_after_init = list(backend.calls)
        backend.idle_ms = 999999
        PowerManager._tick()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        PowerManager.sleep_now()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        PowerManager.set_user_brightness(40)
        self.assertEqual(PowerManager.get_user_brightness(), 40)
        self.assertEqual(self._prefs().get_int("display_brightness"), 40)
        self.assertEqual(backend.calls, calls_after_init)
        self.assertEqual(backend.level, 100)


if __name__ == "__main__":
    unittest.main()
