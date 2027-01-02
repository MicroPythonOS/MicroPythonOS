"""
Graphical test for the AppStore sort dropdown.

Verifies the sort dropdown exists next to the category dropdown, fits in the
top bar, shows the short labels, and changing it rebuilds the list order.
"""

import unittest

import lvgl as lv
import mpos
import mpos.ui

from mpos import App, AppManager
from mpos.ui.testing import get_dropdown_options, wait_for_render


def _get_appstore_activity():
    if not mpos.ui.screen_stack:
        return None
    activity, _, _, _ = mpos.ui.screen_stack[-1]
    return activity


class TestGraphicalAppStoreSort(unittest.TestCase):

    def setUp(self):
        AppManager.start_app("com.micropythonos.appstore")
        wait_for_render(iterations=40)
        self.activity = _get_appstore_activity()
        self.assertIsNotNone(self.activity, "Could not get AppStore activity")
        self.activity.prefs = type("Prefs", (), {"get_string": lambda self, k, d: d})()
        self.activity.apps = [
            App("Alpha", "Me", "Desc", "Long", None, None, "com.test.alpha", "1.0", "test", []),
            App("Zulu", "Me", "Desc", "Long", None, None, "com.test.zulu", "1.0", "test", []),
        ]
        self.activity.apps[0].rating_average = 2.0
        self.activity.apps[0].rating_count = 1
        self.activity.apps[1].rating_average = 4.9
        self.activity.apps[1].rating_count = 5

    def tearDown(self):
        try:
            mpos.ui.back_screen()
        except Exception:
            pass

    def test_sort_dropdown_exists_with_short_labels(self):
        dropdown = self.activity.sort_dropdown
        self.assertIsNotNone(dropdown, "Sort dropdown should exist")
        options = get_dropdown_options(dropdown)
        self.assertEqual(options, ["Smart", "A-Z", "\uf005", "\uf005\uf005", lv.SYMBOL.DOWNLOAD, lv.SYMBOL.SAVE])

    def test_sort_dropdown_fits_next_to_category_dropdown(self):
        cat = self.activity.category_dropdown
        sort = self.activity.sort_dropdown
        cat_x2 = cat.get_x() + cat.get_width()
        sort_x1 = sort.get_x()
        self.assertLessEqual(cat_x2, sort_x1, "Category and sort dropdowns overlap")
        screen_w = lv.screen_active().get_width()
        self.assertLessEqual(sort.get_x() + sort.get_width(), screen_w)

    def test_selecting_rating_sort_reorders_list(self):
        self.activity._sort_mode = "smart"
        self.activity._selected_category = None
        self.activity._icon_pipeline = "none"
        self.activity.create_apps_list()
        wait_for_render(iterations=10)
        self.assertEqual(self.activity._displayed_apps[0].name, "Zulu")

        self.activity._sort_mode = "az"
        self.activity.create_apps_list()
        wait_for_render(iterations=10)
        self.assertEqual(self.activity._displayed_apps[0].name, "Alpha")
