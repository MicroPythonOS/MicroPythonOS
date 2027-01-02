"""Check the colours installed in LVGL, including changes while running."""

import unittest
import lvgl as lv
from mpos import AppearanceManager, SharedPreferences


def _rgb(color):
    return color.red << 16 | color.green << 8 | color.blue


class TestThemeColors(unittest.TestCase):
    def tearDown(self):
        AppearanceManager.init(SharedPreferences("com.micropythonos.settings"))

    def _check(self, color, mode, primary, secondary):
        class Prefs:
            def get_string(self, key, default=None):
                if key == "theme_light_dark":
                    return mode
                if key == "theme_primary_color" and color:
                    return color
                return default

        AppearanceManager.init(Prefs())
        self.assertEqual(AppearanceManager.is_light_mode(), mode == "light")
        self.assertEqual(_rgb(lv.theme_get_color_primary(None)), primary)
        self.assertEqual(_rgb(lv.theme_get_color_secondary(None)), secondary)

    def test_change_palette_and_mode(self):
        self._check(None, "light", 0xF0A010, 0xFBDC05)
        self._check("ff388a", "light", 0xFF388A, 0x641ADF)
        self._check("ff388a", "dark", 0xFF388A, 0xBB87FF)
        self._check("f0a010", "dark", 0xF0A010, 0xFBDC05)
        self._check("ff69b4", "light", 0xFF69B4, 0xFBDC05)
