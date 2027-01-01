"""Graphical tests for the screen-off wake overlay and activity wake locks."""

import os
import unittest

import lvgl as lv

from mpos import DisplayManager, PowerManager, SharedPreferences
from mpos.ui import screen_off_overlay, topmenu, view
from mpos.ui.testing import GraphicalTestCase, get_widget_coords, simulate_click

PREFS_DIR = "prefs/com.micropythonos.settings"
PREFS_FILE = PREFS_DIR + "/config.json"


class _LevelsBackend:

    def __init__(self, level=80):
        self.level = level
        self.calls = []

    def get_backlight(self):
        return self.level

    def set_backlight(self, percent):
        self.calls.append(percent)
        self.level = int(percent)

    def get_inactive_time(self):
        return 0

    def trigger_activity(self):
        pass


class PowerOverlayTestCase(GraphicalTestCase):

    def setUp(self):
        super().setUp()
        self._saved_prefs = None
        try:
            with open(PREFS_FILE, "rb") as f:
                self._saved_prefs = f.read()
        except OSError:
            pass
        self._remove_prefs()
        prefs = SharedPreferences("com.micropythonos.settings")
        editor = prefs.edit()
        editor.put_int("display_brightness", 80)
        editor.put_int("screen_dim_timeout", 30000)
        editor.put_int("screen_off_timeout", 60000)
        editor.commit()
        self.backend = _LevelsBackend(level=80)
        self._saved_display_backend = DisplayManager.backend
        self._saved_power_backend = PowerManager.backend
        DisplayManager.init(backend=self.backend)
        PowerManager.init(backend=self.backend)
        self.clicks = []
        self.button = lv.button(self.screen)
        self.button.set_size(100, 50)
        self.button.align(lv.ALIGN.CENTER, 0, 0)
        label = lv.label(self.button)
        label.set_text("Tap")
        label.center()
        self.button.add_event_cb(lambda e: self.clicks.append(1), lv.EVENT.CLICKED, None)
        lv.group_get_default().add_obj(self.button)
        lv.group_focus_obj(self.button)
        self.wait_for_render()

    def tearDown(self):
        PowerManager.wake()
        self._remove_prefs()
        if self._saved_prefs is not None:
            with open(PREFS_FILE, "wb") as f:
                f.write(self._saved_prefs)
        DisplayManager.backend = self._saved_display_backend
        PowerManager.backend = self._saved_power_backend
        DisplayManager.init()
        PowerManager.init()
        super().tearDown()

    def _remove_prefs(self):
        try:
            os.remove(PREFS_FILE)
        except OSError:
            pass

    def _turn_off(self):
        PowerManager._tick(60000)
        self.wait_for_render()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)
        self.assertTrue(screen_off_overlay.is_visible())
        self.assertEqual(self.backend.level, 0)


class TestScreenOffOverlay(PowerOverlayTestCase):

    def test_overlay_is_on_layer_top_when_off(self):
        self._turn_off()
        overlay = screen_off_overlay._overlay
        self.assertIsNotNone(overlay)
        self.assertEqual(overlay.get_parent(), lv.layer_top())

    def test_first_tap_wakes_without_clicking_underneath(self):
        self._turn_off()
        coords = get_widget_coords(self.button)
        simulate_click(coords["center_x"], coords["center_y"])
        self.wait_for_render()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(self.backend.level, 80)
        self.assertFalse(screen_off_overlay.is_visible())
        self.assertEqual(self.clicks, [])

        simulate_click(coords["center_x"], coords["center_y"])
        self.wait_for_render()
        self.assertEqual(self.clicks, [1])

    def test_key_wakes_and_is_swallowed(self):
        self._turn_off()
        group = lv.group_get_default()
        self.assertEqual(group.get_focused(), screen_off_overlay._overlay)
        group.send_data(lv.KEY.ENTER)
        self.wait_for_render()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(self.backend.level, 80)
        self.assertFalse(screen_off_overlay.is_visible())
        self.assertEqual(self.clicks, [])
        self.assertEqual(group.get_focused(), self.button)

    def test_real_keypad_press_wakes_without_clicking(self):
        from mpos import InputManager

        pressed = [False]
        indev = lv.indev_create()
        indev.set_type(lv.INDEV_TYPE.KEYPAD)

        def read_key(drv, data):
            data.key = lv.KEY.ENTER
            data.state = lv.INDEV_STATE.PRESSED if pressed[0] else lv.INDEV_STATE.RELEASED

        indev.set_read_cb(read_key)
        indev.set_display(lv.display_get_default())
        timer = indev.get_read_timer()
        if timer is not None:
            timer.delete()
        indev.set_group(lv.group_get_default())
        indev.enable(True)
        InputManager.register_indev(indev)
        try:
            self._turn_off()
            pressed[0] = True
            indev.read()
            self.wait_for_render()
            self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
            self.assertFalse(screen_off_overlay.is_visible())
            pressed[0] = False
            indev.read()
            self.wait_for_render()
            self.assertEqual(self.clicks, [])
            self.assertEqual(lv.group_get_default().get_focused(), self.button)
        finally:
            InputManager.unregister_indev(indev)

    def test_set_brightness_removes_overlay(self):
        self._turn_off()
        DisplayManager.set_brightness(50)
        self.wait_for_render()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(self.backend.level, 50)
        self.assertFalse(screen_off_overlay.is_visible())

    def test_wake_lock_removes_overlay(self):
        self._turn_off()
        PowerManager.acquire_wake_lock("test")
        self.wait_for_render()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertEqual(self.backend.level, 80)
        self.assertFalse(screen_off_overlay.is_visible())
        PowerManager.release_wake_lock("test")

    def test_reload_settings_removes_overlay(self):
        self._turn_off()
        prefs = SharedPreferences("com.micropythonos.settings")
        editor = prefs.edit()
        editor.put_int("screen_off_timeout", 120000)
        editor.commit()
        PowerManager.reload_settings()
        self.wait_for_render()
        self.assertEqual(PowerManager.get_state(), PowerManager.STATE_ACTIVE)
        self.assertFalse(screen_off_overlay.is_visible())


class _ActivityBase:
    screen_transition_ms = 0

    def onStart(self, screen):
        pass

    def onResume(self, screen):
        pass

    def onStop(self, screen):
        pass

    def onPause(self, screen):
        pass

    def onDestroy(self, screen):
        pass


class _KeepOnActivity(_ActivityBase):
    keep_screen_on = True


class _NormalActivity(_ActivityBase):
    pass


class TestKeepScreenOn(PowerOverlayTestCase):

    def test_activity_keep_screen_on_holds_and_releases_lock(self):
        saved_stack = view.screen_stack[:]
        try:
            view.setContentView(_KeepOnActivity(), lv.obj())
            self.assertTrue(PowerManager.has_wake_lock())
            view.setContentView(_NormalActivity(), lv.obj())
            self.assertFalse(PowerManager.has_wake_lock())
            view.setContentView(_KeepOnActivity(), lv.obj())
            self.assertTrue(PowerManager.has_wake_lock())
            view.remove_and_stop_current_activity()
            self.assertFalse(PowerManager.has_wake_lock())
        finally:
            view.screen_stack[:] = saved_stack


class TestScreenStateNotifications(PowerOverlayTestCase):

    def test_activity_receives_screen_off_and_on(self):
        events = []

        class _ScreenActivity(_ActivityBase):
            def onScreenOff(self):
                events.append("off")

            def onScreenOn(self):
                events.append("on")

        saved_stack = view.screen_stack[:]
        try:
            view.setContentView(_ScreenActivity(), lv.obj())
            self._turn_off()
            self.assertEqual(events, ["off"])
            PowerManager.wake()
            self.wait_for_render()
            self.assertEqual(events, ["off", "on"])
        finally:
            view.screen_stack[:] = saved_stack

    def test_notification_bar_timers_pause_while_off(self):
        class _FakeTimer:
            def __init__(self):
                self.paused = 0
                self.resumed = 0

            def pause(self):
                self.paused += 1

            def resume(self):
                self.resumed += 1

        saved_timers = topmenu._screen_timers
        timers = [_FakeTimer(), _FakeTimer()]
        topmenu._screen_timers = timers
        try:
            PowerManager._emit(PowerManager.EVENT_SCREEN_OFF)
            self.assertEqual([timer.paused for timer in timers], [1, 1])
            PowerManager._emit(PowerManager.EVENT_SCREEN_ON)
            self.assertEqual([timer.resumed for timer in timers], [1, 1])
        finally:
            topmenu._screen_timers = saved_timers

    def test_touch_does_not_wake_when_touch_wake_source_disabled(self):
        saved_sources = list(PowerManager._wake_sources)
        saved_enabled = (
            set(PowerManager._enabled_wake_sources)
            if PowerManager._enabled_wake_sources is not None
            else None
        )
        try:
            PowerManager.clear_wake_sources()
            PowerManager.register_wake_source(PowerManager.WAKE_POWER_BUTTON, "Power button", default=True)
            PowerManager.register_wake_source(PowerManager.WAKE_TOUCH, "Touch", default=False)
            PowerManager.init(backend=self.backend)
            self._turn_off()
            self.simulate_click(160, 120)
            self.assertEqual(PowerManager.get_state(), PowerManager.STATE_OFF)
            self.assertTrue(screen_off_overlay.is_visible())
            self.assertEqual(self.clicks, [])
        finally:
            PowerManager._wake_sources = saved_sources
            PowerManager._enabled_wake_sources = saved_enabled


class _NoDisplayBackend:

    def get_backlight(self):
        return 100

    def set_backlight(self, percent):
        pass

    def get_inactive_time(self):
        return 0


class _OnOffBackend(_NoDisplayBackend):

    def __init__(self):
        self.level = 1

    def get_backlight(self):
        return self.level

    def set_backlight(self, percent):
        self.level = 1 if percent else 0


class TestSettingsRows(PowerOverlayTestCase):

    def test_display_rows_follow_display_control(self):
        from mpos import AppManager

        saved_stack = view.screen_stack[:]
        try:
            self.assertTrue(AppManager.execute_script(
                "builtin/apps/com.micropythonos.settings/settings.py",
                "Settings",
                "builtin/apps/com.micropythonos.settings/",
                app_fullname="com.micropythonos.settings",
            ))
            self.wait_for_render()
            activity = view.screen_stack[-1][0]
            rows = {setting["title"]: setting for setting in activity.settings}
            for title in ("Display Brightness", "Screen Dim", "Screen Off"):
                self.assertTrue(title in rows, title)
                self.assertTrue(rows[title]["should_show"])

            DisplayManager.init(backend=_NoDisplayBackend())
            intent = activity.getIntent()
            rows = {setting["title"]: setting for setting in intent.extras["settings"]}
            for title in ("Display Brightness", "Screen Dim", "Screen Off"):
                self.assertTrue(title in rows, title)
                self.assertFalse(rows[title]["should_show"])

            DisplayManager.init(backend=_OnOffBackend())
            intent = activity.getIntent()
            rows = {setting["title"]: setting for setting in intent.extras["settings"]}
            self.assertFalse(rows["Display Brightness"]["should_show"])
            self.assertFalse(rows["Screen Dim"]["should_show"])
            self.assertTrue(rows["Screen Off"]["should_show"])

            saved_sources = list(PowerManager._wake_sources)
            try:
                PowerManager.clear_wake_sources()
                intent = activity.getIntent()
                rows = {setting["title"]: setting for setting in intent.extras["settings"]}
                self.assertTrue("Wake Sources" in rows)
                self.assertFalse(rows["Wake Sources"]["should_show"])

                PowerManager.register_wake_source(PowerManager.WAKE_TOUCH, "Touch", default=True)
                PowerManager.register_wake_source(PowerManager.WAKE_WRIST_RAISE, "Wrist raise", default=False)
                intent = activity.getIntent()
                rows = {setting["title"]: setting for setting in intent.extras["settings"]}
                self.assertTrue(rows["Wake Sources"]["should_show"])
                self.assertEqual(rows["Wake Sources"]["ui"], "checkboxes")
                self.assertEqual(
                    rows["Wake Sources"]["ui_options"],
                    [("Touch", "touch"), ("Wrist raise", "wrist_raise")],
                )
                self.assertEqual(
                    rows["Wake Sources"]["locked_ui_options"],
                    [("Power reset", "power_reset")],
                )
            finally:
                PowerManager._wake_sources = saved_sources
        finally:
            view.screen_stack[:] = saved_stack


if __name__ == "__main__":
    unittest.main()
