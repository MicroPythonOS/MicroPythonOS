"""Unit tests for mpos.display_manager.DisplayManager."""

import os
import time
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


class DelayedDisplayBackend(FakeDisplayBackend):

    def __init__(self, level=100, delay_ms=10):
        super().__init__(level=level)
        self.delay_ms = delay_ms
        self.pending = None
        self.apply_at = 0

    def set_backlight(self, percent):
        self.calls.append(percent)
        self.pending = int(percent)
        self.apply_at = time.ticks_add(time.ticks_ms(), self.delay_ms)

    def get_backlight(self):
        if self.pending is not None and time.ticks_diff(time.ticks_ms(), self.apply_at) >= 0:
            self.level = self.pending
            self.pending = None
        return self.level


class NoDisplayBackend:

    def get_backlight(self):
        return 100

    def set_backlight(self, percent):
        pass


class NoPowerBackend:

    def get_inactive_time(self):
        return 0

    def trigger_activity(self):
        pass


class DisplayManagerTestCase(unittest.TestCase):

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
        DisplayManager.init(backend=NoDisplayBackend())
        PowerManager.init(backend=NoPowerBackend())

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


class TestDisplayManagerExport(unittest.TestCase):

    def test_display_manager_is_exported(self):
        import mpos
        self.assertTrue("DisplayManager" in mpos.__all__)
        self.assertTrue(callable(DisplayManager.set_brightness))

    def test_brightness_api_moved_off_power_manager(self):
        for name in ("has_display_control", "has_levels", "get_user_brightness", "set_user_brightness"):
            self.assertFalse(hasattr(PowerManager, name), name)


class TestBacklightDetection(DisplayManagerTestCase):

    def test_probes_levels_and_applies_saved_brightness(self):
        self._write_prefs({"display_brightness": 80})
        backend = FakeDisplayBackend(level=40)
        DisplayManager.init(backend=backend)
        self.assertTrue(DisplayManager.has_brightness_control())
        self.assertTrue(DisplayManager.has_brightness_levels())
        self.assertEqual(backend.level, 80)
        self.assertEqual(backend.calls, [30, 40, 80])

    def test_applies_default_brightness_when_not_saved(self):
        backend = FakeDisplayBackend(level=30)
        DisplayManager.init(backend=backend)
        self.assertEqual(DisplayManager.get_brightness(), 100)
        self.assertEqual(backend.level, 100)
        self.assertEqual(backend.calls, [30, 30, 100])

    def test_onoff_pin_has_control_but_no_levels(self):
        backend = FakeDisplayBackend(level=1, mode="onoff")
        DisplayManager.init(backend=backend)
        self.assertTrue(DisplayManager.has_brightness_control())
        self.assertFalse(DisplayManager.has_brightness_levels())

    def test_noop_display_has_no_control(self):
        backend = FakeDisplayBackend(level=100, mode="noop")
        DisplayManager.init(backend=backend)
        self.assertFalse(DisplayManager.has_brightness_control())
        self.assertFalse(DisplayManager.has_brightness_levels())

    def test_missing_display_skips_probe(self):
        backend = FakeDisplayBackend(level=-1, mode="missing")
        DisplayManager.init(backend=backend)
        self.assertFalse(DisplayManager.has_brightness_control())
        self.assertFalse(DisplayManager.has_brightness_levels())
        self.assertEqual(backend.calls, [])

    def test_probe_waits_for_delayed_backlight_update(self):
        self._write_prefs({"display_brightness": 80})
        backend = DelayedDisplayBackend(level=40, delay_ms=10)
        DisplayManager.init(backend=backend)
        self.assertTrue(DisplayManager.has_brightness_control())
        self.assertTrue(DisplayManager.has_brightness_levels())
        time.sleep_ms(30)
        self.assertEqual(backend.get_backlight(), 80)

    def test_backend_can_declare_levels(self):
        class DeclaringBackend(FakeDisplayBackend):
            def supports_levels(self):
                return False

        backend = DeclaringBackend(level=100)
        DisplayManager.init(backend=backend)
        self.assertTrue(DisplayManager.has_brightness_control())
        self.assertFalse(DisplayManager.has_brightness_levels())

    def test_board_assigned_backend_used_by_init(self):
        backend = FakeDisplayBackend(level=50)
        DisplayManager.backend = backend
        DisplayManager.init()
        self.assertEqual(backend.level, 100)
        self.assertTrue(DisplayManager.has_brightness_control())


class TestBrightnessAndPersistence(DisplayManagerTestCase):

    def test_get_brightness_before_init_reads_and_clamps_pref(self):
        self._write_prefs({"display_brightness": 150})
        DisplayManager._initialized = False
        self.assertEqual(DisplayManager.get_brightness(), 100)
        self._write_prefs({"display_brightness": -5})
        self.assertEqual(DisplayManager.get_brightness(), 0)

    def test_reads_existing_string_brightness_key(self):
        self._write_prefs({"display_brightness": "70"})
        backend = FakeDisplayBackend(level=70)
        DisplayManager.init(backend=backend)
        self.assertEqual(DisplayManager.get_brightness(), 70)
        self.assertEqual(backend.level, 70)

    def test_set_brightness_persists_and_applies(self):
        backend = FakeDisplayBackend(level=100)
        DisplayManager.init(backend=backend)
        DisplayManager.set_brightness("55")
        self.assertEqual(DisplayManager.get_brightness(), 55)
        self.assertEqual(backend.level, 55)
        self.assertEqual(self._prefs().get_int("display_brightness"), 55)

    def test_set_brightness_without_persist_does_not_write_pref(self):
        self._write_prefs({"display_brightness": 80})
        backend = FakeDisplayBackend(level=80)
        DisplayManager.init(backend=backend)
        DisplayManager.set_brightness(45, persist=False)
        self.assertEqual(DisplayManager.get_brightness(), 45)
        self.assertEqual(backend.level, 45)
        self.assertEqual(self._prefs().get_int("display_brightness"), 80)

    def test_set_brightness_clamps_and_ignores_invalid(self):
        backend = FakeDisplayBackend(level=100)
        DisplayManager.init(backend=backend)
        DisplayManager.set_brightness(200)
        self.assertEqual(DisplayManager.get_brightness(), 100)
        DisplayManager.set_brightness(-5)
        self.assertEqual(DisplayManager.get_brightness(), 0)
        DisplayManager.set_brightness("abc")
        DisplayManager.set_brightness(None)
        self.assertEqual(DisplayManager.get_brightness(), 0)

    def test_reload_settings_applies_when_active(self):
        backend = FakeDisplayBackend(level=100)
        DisplayManager.init(backend=backend)
        self._write_prefs({"display_brightness": 65})
        DisplayManager.reload_settings()
        self.assertEqual(DisplayManager.get_brightness(), 65)
        self.assertEqual(backend.level, 65)

    def test_reload_settings_does_not_clobber_power_override(self):
        backend = FakeDisplayBackend(level=100)
        DisplayManager.init(backend=backend)
        DisplayManager._set_power_brightness(20)
        self._write_prefs({"display_brightness": 65})
        DisplayManager.reload_settings()
        self.assertEqual(DisplayManager.get_brightness(), 65)
        self.assertEqual(backend.level, 20)
        DisplayManager._set_power_brightness(None)
        self.assertEqual(backend.level, 65)

    def test_dormant_without_brightness_control(self):
        backend = FakeDisplayBackend(level=100, mode="noop")
        DisplayManager.init(backend=backend)
        calls_after_init = list(backend.calls)
        DisplayManager.set_brightness(40)
        self.assertEqual(DisplayManager.get_brightness(), 40)
        self.assertEqual(self._prefs().get_int("display_brightness"), 40)
        self.assertEqual(backend.calls, calls_after_init)
        self.assertEqual(backend.level, 100)

    def test_power_brightness_override_preserves_user_brightness(self):
        self._write_prefs({"display_brightness": 80})
        backend = FakeDisplayBackend(level=80)
        DisplayManager.init(backend=backend)
        DisplayManager._set_power_brightness(24)
        self.assertEqual(backend.level, 24)
        self.assertEqual(DisplayManager.get_brightness(), 80)
        DisplayManager._set_power_brightness(None)
        self.assertEqual(backend.level, 80)


if __name__ == "__main__":
    unittest.main()
