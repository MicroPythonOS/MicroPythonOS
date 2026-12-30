import unittest

import lvgl as lv
from mpos import AppManager, AppearanceManager, AudioManager, DisplayMetrics, wait_for_render
from mpos.ui import screen_stack, topmenu


class TestSystemLayout(unittest.TestCase):
    def setUp(self):
        AppManager.restart_launcher()
        wait_for_render(20)

    def test_clock_reserves_room_for_wide_digits(self):
        bar = topmenu.notification_bar
        clock = bar.get_child(0)
        saved = clock.get_text()
        try:
            widths = []
            for text in ("00:00:00", "11:11:11", "23:59:59"):
                clock.set_text(text)
                bar.update_layout()
                widths.append(clock.get_width())
            self.assertEqual(min(widths), max(widths))
        finally:
            clock.set_text(saved)

    def test_app_theme_preserves_font_size(self):
        class Theme:
            def get_string(self, key, default=None):
                return default

        saved = AppearanceManager._system_font_size
        try:
            AppearanceManager._system_font_size = "large"
            AppearanceManager.init(Theme())
            self.assertEqual(AppearanceManager._system_font_size, "large")
        finally:
            AppearanceManager._system_font_size = saved

    def test_grid(self):
        screen = lv.screen_active()
        first = screen.get_child(0)
        right = first
        for i in range(screen.get_child_count()):
            tile = screen.get_child(i)
            if tile.get_y() == first.get_y():
                right = tile
            icon = tile.get_child(0)
            label = tile.get_child(1)
            self.assertTrue(label.get_y() > icon.get_y() + icon.get_height())
            self.assertTrue(label.get_y() + label.get_height() <= tile.get_height())
        self.assertTrue(abs(first.get_x() - (screen.get_content_width() - right.get_x() - right.get_width())) <= 1)

    def test_incomplete_row_starts_in_first_column(self):
        screen = lv.screen_active()
        first = screen.get_child(0)
        count = screen.get_child_count()
        columns = 1
        while columns < count and screen.get_child(columns).get_y() == first.get_y():
            columns += 1
        self.assertTrue(count > columns)
        visible = columns + min(3, columns - 1, count - columns)
        try:
            for i in range(visible, count):
                screen.get_child(i).add_flag(lv.obj.FLAG.HIDDEN)
            screen.update_layout()
            for i in range(visible - columns):
                self.assertEqual(screen.get_child(columns + i).get_x(), screen.get_child(i).get_x())
        finally:
            for i in range(visible, count):
                screen.get_child(i).remove_flag(lv.obj.FLAG.HIDDEN)

    def test_drawer(self):
        topmenu.open_drawer()
        try:
            wait_for_render(20)
            row = topmenu._drawer_slider.get_parent()
            self.assertEqual(row.get_child(0).get_text(), "Brightness")
            self.assertTrue(topmenu.drawer.get_style_pad_left(lv.PART.MAIN) > 2)
            volume = topmenu._volume_slider
            self.assertEqual(volume.get_parent().get_child(0).get_text(), "Volume")
            self.assertEqual(volume.get_x(), topmenu._drawer_slider.get_x())
            self.assertEqual(volume.get_width(), topmenu._drawer_slider.get_width())
            self.assertIn(volume, topmenu._drawer_focusables)
            for button in topmenu._drawer_focusables[2:]:
                self.assertTrue(button.get_x() + button.get_width() <= button.get_parent().get_content_width())
        finally:
            topmenu.close_drawer(animate=False)

    def test_volume(self):
        from mpos.testing.mocks import MockSharedPreferences

        manager = AudioManager.get()
        old_volume, old_prefs = manager.get_volume(), manager._audio_prefs
        prefs = MockSharedPreferences("test.drawer.volume")
        editor = prefs.edit()
        editor.put_int("volume", 61)
        editor.commit()
        manager._audio_prefs = prefs
        try:
            manager.set_volume(27)
            topmenu.open_drawer()
            wait_for_render(20)
            slider = topmenu._volume_slider
            self.assertEqual(slider.get_value(), 27)
            slider.set_value(0, False)
            slider.send_event(lv.EVENT.VALUE_CHANGED, None)
            self.assertEqual(manager.get_volume(), 0)
            self.assertEqual(prefs.get_int("volume", -1), 61)
            slider.send_event(lv.EVENT.RELEASED, None)
            self.assertEqual(prefs.get_int("volume", -1), 0)
            topmenu.close_drawer(animate=False)
            manager.set_volume(83)
            topmenu.open_drawer()
            self.assertEqual(slider.get_value(), 83)
            self.assertEqual(prefs.get_int("volume", -1), 0)
        finally:
            topmenu.close_drawer(animate=False)
            manager._audio_prefs = old_prefs
            manager.set_volume(old_volume)

    def test_settings_icons(self):
        AppManager.start_app("com.micropythonos.settings")
        wait_for_render(20)
        settings = screen_stack[-1][0]
        try:
            left = None
            for row in settings.settings:
                if "cont" not in row:
                    continue
                container = row["cont"]
                title = container.get_child(0)
                value = row["value_label"]
                icon = container.get_child(2)
                self.assertEqual(icon.get_text(), settings.setting_icons.get(row["key"], lv.SYMBOL.SETTINGS))
                self.assertTrue(icon.get_x() + icon.get_width() <= title.get_x())
                self.assertEqual(title.get_x(), value.get_x())
                if left is None:
                    left = icon.get_x()
                self.assertEqual(icon.get_x(), left)
        finally:
            settings.finish()

    def test_font_picker(self):
        AppManager.start_app("com.micropythonos.settings")
        wait_for_render(20)
        main = settings = screen_stack[-1][0]
        try:
            # The Appearance submenu, when installed, owns the font picker.
            for row in main.settings:
                if row["key"] == "appearance":
                    main.startSettingActivity(row)
                    wait_for_render(20)
                    settings = screen_stack[-1][0]
                    self.assertTrue(settings is not main)
                    break
            pref = next(s for s in settings.settings if s["key"] == "system_font_size")
            settings.startSettingActivity(pref)
            wait_for_render(20)
            picker = screen_stack[-1][0]
            try:
                options = picker.radio_container
                self.assertEqual(options.get_child_count(), 3)
                for i in range(3):
                    self.assertEqual(options.get_child(i).get_width(), options.get_content_width())
            finally:
                picker.cancel_input()
        finally:
            wait_for_render(20)
            if settings is not main:
                settings.finish()
                wait_for_render(20)
            main.finish()

    def test_icon_scaling(self):
        saved = DisplayMetrics.width(), DisplayMetrics.height()
        try:
            # Exercise the same drawer after returning to a compact display.
            for width, height, size, scale in ((1024, 600, 80, 320), (800, 480, 64, 256), (320, 240, 64, 256)):
                DisplayMetrics.set_resolution(width, height)
                topmenu.refresh_layout()
                AppManager.restart_launcher()
                wait_for_render(20)
                tile = lv.screen_active().get_child(0)
                icon = lv.image.__cast__(tile.get_child(0))
                self.assertEqual(icon.get_width(), size)
                self.assertEqual(icon.get_scale(), scale)
                self.assertTrue(tile.get_child(1).get_y() > icon.get_y() + size)
                for button in topmenu._drawer_focusables[-5:]:
                    symbol = button.get_child(0)
                    self.assertEqual(symbol.get_style_transform_scale_x(lv.PART.MAIN), scale)
                    self.assertEqual(symbol.get_style_transform_scale_y(lv.PART.MAIN), scale)
        finally:
            DisplayMetrics.set_resolution(*saved)
            topmenu.refresh_layout()
            AppManager.restart_launcher()
            wait_for_render(20)

    def test_font_size(self):
        saved = DisplayMetrics.width(), DisplayMetrics.height()
        try:
            for width, height, size in ((320, 240, 12), (240, 320, 12), (480, 320, 16), (800, 480, 20), (1024, 600, 24)):
                DisplayMetrics.set_resolution(width, height)
                self.assertEqual(AppearanceManager.system_font_size("auto"), size)
                self.assertTrue(AppearanceManager.system_font_size("large") > size)
                self.assertTrue(AppearanceManager.system_font_size("small") < size)
        finally:
            DisplayMetrics.set_resolution(*saved)
