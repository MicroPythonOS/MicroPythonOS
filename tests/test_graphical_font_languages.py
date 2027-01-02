"""Check actual glyph resolution including LVGL fallback chains."""

import sys
import unittest
import lvgl as lv
from mpos import FontManager
from mpos.ui.testing import wait_for_render


class TestLanguageFonts(unittest.TestCase):
    def assert_glyphs(self, font, text):
        for char in text:
            glyph = lv.font_glyph_dsc_t()
            # Call LVGL's lookup, not the descriptor callback (which
            # checks just one font). Missing glyphs also have a width.
            found = lv.font_t.get_glyph_dsc(font, glyph, ord(char), 0)
            self.assertTrue(found and not glyph.is_placeholder, char)

    def test_latin(self):
        text = "FrançaisEspañol¿¡ŒœŸÁÉÍÓÖŐÚÜŰáéíóöőúüű"
        for size in (12, 16, 20, 24):
            font = FontManager.getFont(size=size)
            self.assert_glyphs(font, text + lv.SYMBOL.LEFT)
            self.assertEqual(font.line_height, getattr(lv, "font_montserrat_%d" % size).line_height)
        self.assert_glyphs(FontManager.getFont(emoji=True), text)

    def test_chinese(self):
        from mpos.ui import topmenu
        text = "简体中文，钱包设置。"
        if sys.platform in ("linux", "darwin"):
            with open("../scripts/fonts/zh-Hans.txt") as source:
                self.assertTrue(FontManager.supports_chinese())
                self.assert_glyphs(FontManager.getFont(), source.read().strip())
        elif not FontManager.supports_chinese():
            # A device flashed without preloading /data has no Chinese font.
            return
        for size in (12, 16, 20, 24):
            self.assert_glyphs(FontManager.getFont(size=size), text)
        self.assert_glyphs(FontManager.getFont(emoji=True), text)
        self.assert_glyphs(topmenu.drawer_notifications_title.get_style_text_font(lv.PART.MAIN), "暂无通知")

    def test_theme(self):
        previous = lv.screen_active()
        screen = lv.obj()
        try:
            lv.screen_load(screen)
            label = lv.label(screen)
            label.set_text("Árvíztűrő tükörfúrógép")
            FontManager._clear_cache()
            wait_for_render(3)
            self.assert_glyphs(label.get_style_text_font(lv.PART.MAIN), "ŐőŰű")
        finally:
            lv.screen_load(previous)
            screen.delete()
