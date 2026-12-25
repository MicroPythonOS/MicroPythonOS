import sys
import unittest

from mpos import AppManager, SharedPreferences, click_button, click_label, i18n, wait_for_text
from mpos.ui.testing import get_widget_coords, simulate_click, wait_for_widget
from mpos.ui import back_screen, screen_stack, topmenu


class TestLanguageSettings(unittest.TestCase):
    @unittest.skipIf(sys.platform == "esp32", "Desktop preferences only")
    def test_switch_languages(self):
        AppManager.start_app("com.micropythonos.settings")
        self.assertTrue(wait_for_text("Wi-Fi", timeout=10))
        settings = screen_stack[-1][0]
        for label, code in list(i18n.LANGUAGES[1:]) + [i18n.LANGUAGES[0]]:
            self.assertTrue(click_label(i18n.tr("Language")))
            self.assertTrue(wait_for_text(label, timeout=10))
            picker = screen_stack[-1][0]
            index = i18n.LANGUAGES.index((label, code))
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
