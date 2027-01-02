"""
test_graphical_appstore_narrow.py - Verify the AppDetail action buttons fit on
small screens such as the LilyGO T-Watch S3 Plus (240x240).

Regression test for the report that an installed app with an available update
showed Uninstall and Open taking the whole row with the Update button missing.
"""

import sys
import unittest

import lvgl as lv

sys.path.insert(0, "builtin/apps/com.micropythonos.appstore")
import app_detail
AppDetail = app_detail.AppDetail

from mpos.ui.testing import wait_for_render
from mpos import AppManager


class _MockApp:
    download_url = "https://example.com/app.mpk"
    fullname = "com.test.narrow"
    version = "2.0"


class TestAppDetailNarrowScreenButtons(unittest.TestCase):

    def setUp(self):
        self.screen = lv.obj()
        self.screen.set_size(240, 240)
        lv.screen_load(self.screen)

        self.buttoncont = lv.obj(self.screen)
        self.buttoncont.set_flex_flow(lv.FLEX_FLOW.ROW)
        self.buttoncont.set_size(240, lv.SIZE_CONTENT)

        self.detail = type("MockDetail", (), {})()
        self.detail.action_label_install = "Install"
        self.detail.action_label_uninstall = "Uninstall"
        self.detail.install_button = None
        self.detail.install_label = None
        self.detail.update_button = None
        self.detail._open_button = None
        self.detail._sync_open_button = lambda: AppDetail._sync_open_button(self.detail)
        self.detail._sync_rate_cont = lambda: None
        self.detail._update_version_labels = lambda: None
        self.detail.install_label = None
        self.detail.set_install_label = self._mock_set_install_label
        self.detail.app = _MockApp()

        self._orig_is_installed = AppManager.is_installed_by_name
        self._orig_is_update = AppManager.is_update_available
        AppManager.is_installed_by_name = lambda fullname: True
        AppManager.is_update_available = lambda fullname, version: True
        wait_for_render(2)

    def tearDown(self):
        AppManager.is_installed_by_name = self._orig_is_installed
        AppManager.is_update_available = self._orig_is_update
        lv.screen_load(lv.obj())
        wait_for_render(2)

    def _mock_set_install_label(self, app_fullname):
        self.detail.install_label.set_text("Uninstall")

    def test_all_three_buttons_visible_and_within_screen_width(self):
        AppDetail.add_action_buttons(self.detail, self.buttoncont, self.detail.app)
        wait_for_render(5)

        self.assertIsNotNone(self.detail.update_button,
                             "Update button must be created when an update is available")
        buttons = [
            ("install", self.detail.install_button),
            ("update", self.detail.update_button),
            ("open", self.detail._open_button),
        ]
        for name, button in buttons:
            self.assertFalse(button.has_flag(lv.obj.FLAG.HIDDEN), name + " button hidden")
            self.assertTrue(button.get_width() > 0, name + " button has zero width")
            self.assertTrue(button.get_x() >= 0, name + " button left of container")
            right = button.get_x() + button.get_width()
            self.assertTrue(right <= 240,
                            "%s button extends past screen: right=%d width=%d x=%d" % (
                                name, right, button.get_width(), button.get_x()))


if __name__ == "__main__":
    unittest.main()
