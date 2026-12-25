import unittest

from mpos import AppManager, USBManager, click_button, click_label, find_text_on_screen, wait_for_text
from mpos.ui import back_screen, screen_stack


class TestAdvancedSettings(unittest.TestCase):
    def test_device_controls(self):
        AppManager.start_app("com.micropythonos.settings")
        self.assertTrue(wait_for_text("Wi-Fi", timeout=10))
        main = screen_stack[-1][0]
        self.assertTrue(find_text_on_screen("Timezone"))
        self.assertFalse(find_text_on_screen("Format internal data partition"))
        self.assertFalse(find_text_on_screen("Check IMU Calibration"))

        self.assertTrue(click_label("Advanced"))
        self.assertTrue(wait_for_text("Auto Start App", timeout=10))
        advanced = screen_stack[-1][0]
        self.assertIs(advanced.prefs, main.prefs)
        self.assertTrue(find_text_on_screen("Calibrate IMU"))
        self.assertEqual(bool(find_text_on_screen("USB Host Mode")), bool(USBManager.is_available()))

        for key in ("boot_mode", "format_internal_data_partition", "format_sdcard_fat32"):
            row = next(item for item in advanced.settings if item["key"] == key)
            self.assertTrue(row["dont_persist"])
            self.assertTrue(click_label(row["title"]))
            self.assertTrue(wait_for_text("Cancel", timeout=10))
            self.assertTrue(click_button("Cancel"))
            self.assertTrue(wait_for_text("Auto Start App", timeout=10))
            self.assertIs(screen_stack[-1][0], advanced)

        back_screen()
        self.assertTrue(wait_for_text("Wi-Fi", timeout=10))
        self.assertIs(screen_stack[-1][0], main)
        back_screen()
