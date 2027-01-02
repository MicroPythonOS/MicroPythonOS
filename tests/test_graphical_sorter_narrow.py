import unittest

import lvgl as lv

from mpos import AppManager, DisplayMetrics, SharedPreferences, wait_for_render
from mpos.ui import screen_stack


APP_NAME = "com.micropythonos.sorter"


def _clear_sorter_prefs():
    prefs = SharedPreferences(APP_NAME)
    editor = prefs.edit()
    editor.remove_all()
    editor.commit()


class TestSorterNarrowLayout(unittest.TestCase):

    def setUp(self):
        self._orig_resolution = (DisplayMetrics.width(), DisplayMetrics.height())
        AppManager.restart_launcher()
        wait_for_render(10)
        _clear_sorter_prefs()
        result = AppManager.start_app(APP_NAME)
        self.assertTrue(result, "Sorter should start")
        wait_for_render(10)
        self.act = screen_stack[-1][0]

    def tearDown(self):
        DisplayMetrics.set_resolution(*self._orig_resolution)
        try:
            from mpos import ui

            ui.back_screen()
            wait_for_render(5)
        except Exception:
            pass

    def _check_tubes_fit(self, tubes, capacity, width=240, height=240):
        DisplayMetrics.set_resolution(width, height)
        act = self.act
        act.tubes = tubes
        act.capacity = capacity
        act.emoji_order = list(range(20))
        act.selected = -1
        act._last_ts = 0
        act.build_board()
        wait_for_render(5)

        self.assertIsNotNone(act.container)
        self.assertFalse(act.container.has_flag(lv.obj.FLAG.SCROLLABLE))
        self.assertEqual(len(act.tube_widgets), len(tubes))
        for index, border in enumerate(act.tube_widgets):
            self.assertFalse(
                border.has_flag(lv.obj.FLAG.SCROLLABLE),
                "tube %s should not be scrollable" % index,
            )
            self.assertTrue(border.get_width() > 0)
            self.assertTrue(border.get_x() >= 0)
            self.assertTrue(
                border.get_x() + border.get_width() <= width,
                "tube %s extends past the screen" % index,
            )
        for tube_index, images in enumerate(act.emoji_images):
            for img in images:
                self.assertTrue(img.get_x() >= 0)
                self.assertTrue(
                    img.get_x() + img.get_width() <= width,
                    "emoji in tube %s extends past the screen" % tube_index,
                )

    def test_eight_tubes_fit_on_240x240(self):
        tubes = [[i % 6] * 5 for i in range(6)] + [[], []]
        self._check_tubes_fit(tubes, 5)

    def test_ten_tubes_fit_on_240x240(self):
        tubes = [[i % 8] * 5 for i in range(8)] + [[], []]
        self._check_tubes_fit(tubes, 5)


if __name__ == "__main__":
    unittest.main()
