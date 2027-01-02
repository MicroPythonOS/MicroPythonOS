import sys
import unittest

from mpos import AppManager, SharedPreferences, click_button, click_label, i18n, wait_for_text
from mpos.ui.testing import get_widget_coords, simulate_click, wait_for_widget
from mpos.ui import back_screen, screen_stack, topmenu


class TestLanguageSettings(unittest.TestCase):
    def test_translated_rows_keep_widget_handles(self):
        from mpos import SettingsActivity
        import lvgl as lv

        row = {"title": "Font size", "key": "font_size"}
        activity = SettingsActivity()
        activity.settings = [row]
        activity.prefs = SharedPreferences(i18n.SETTINGS + ".test")
        screen = lv.obj()
        previous = i18n.get_language(), i18n._messages
        try:
            i18n._language, i18n._messages = "test", {"Font size": "Taille"}
            activity.onResume(screen)
            self.assertEqual(row["title"], "Font size")
            self.assertEqual(row["cont"].get_child(0).get_text(), "Taille")
            self.assertIs(row["value_label"], row["cont"].get_child(1))
        finally:
            i18n._language, i18n._messages = previous
            screen.delete()

    @unittest.skipIf(sys.platform == "esp32", "Desktop preferences only")
    def test_switch_languages(self):
        AppManager.start_app("com.micropythonos.settings")
        self.assertTrue(wait_for_text("Wi-Fi", timeout=10))
        settings = screen_stack[-1][0]
        from mpos import FontManager
        self.assertTrue(FontManager._chinese_data is None)
        languages = i18n.LANGUAGES
        for label, code in list(languages[1:]) + [languages[0]]:
            self.assertTrue(click_label(i18n.tr("Language")))
            self.assertTrue(wait_for_text(label, timeout=10))
            self.assertTrue(bool(FontManager._chinese_data))
            picker = screen_stack[-1][0]
            index = languages.index((label, code))
            option = picker.radio_container.get_child(index)
            self.assertEqual(option.get_text(), label)
            option.scroll_to_view_recursive(False)
            option.update_layout()
            bounds = get_widget_coords(option)
            simulate_click(bounds["center_x"], bounds["center_y"])
            self.assertTrue(wait_for_widget(lambda: picker.active_radio_index == index))
            self.assertTrue(click_button(i18n.tr("Save")))
            self.assertTrue(wait_for_text(i18n.tr("Language"), timeout=10))
            self.assertIs(screen_stack[-1][0], settings)
            self.assertEqual(SharedPreferences("com.micropythonos.settings").get_string("language"), code)
            self.assertEqual(i18n.get_language(), code)
            self.assertTrue(i18n.tr("Notifications") in topmenu.drawer_notifications_title.get_text())
        back_screen()
