import gc
import unittest

import lvgl as lv
from mpos import AppManager, Notification, get_widget_coords
from mpos.ui import topmenu


SETTINGS = "com.micropythonos.settings"


class TestNotificationIcons(unittest.TestCase):
    def setUp(self):
        self.parent = lv.obj(lv.layer_top())
        self.parent.set_size(lv.pct(100), lv.pct(100))
        self.parent.set_style_pad_all(0, lv.PART.MAIN)

    def tearDown(self):
        self.parent.delete()
        gc.collect()

    def render(self, **kwargs):
        self.parent.clean()
        notification = Notification(notification_id="example", title="Example", **kwargs)
        card = topmenu._build_drawer_notification_item(self.parent, notification)
        card.update_layout()
        self.assertEqual(card.get_child_count(), 2)
        return card.get_child(0)

    def test_installed_sender_and_wrapped_text(self):
        icon = self.render(app_fullname=SETTINGS, text="Long notification message. " * 8)
        self.assertTrue(isinstance(icon, lv.image))
        self.assertTrue(icon.get_scale() > 0)
        card = icon.get_parent()
        content = card.get_child(1)
        self.assertTrue(get_widget_coords(icon)["x2"] < get_widget_coords(content)["x1"])
        self.assertTrue(get_widget_coords(content.get_child(1))["y2"] <= get_widget_coords(card)["y2"])
        self.assertTrue(icon.get_width() <= card.get_content_height())

    def test_system_and_app_icons_share_one_column(self):
        image = self.render(app_fullname=SETTINGS)
        coords = get_widget_coords(image)
        label = self.render()
        self.assertEqual(get_widget_coords(label), coords)

    def test_explicit_symbol(self):
        icon = self.render(app_fullname=SETTINGS, icon=lv.SYMBOL.WARNING)
        self.assertEqual(icon.get_text(), lv.SYMBOL.WARNING)

    def test_text_icon_fits_without_wrapping(self):
        icon = self.render(icon="INFO")
        bounds = lv.point_t()
        lv.text_get_size(bounds, "INFO", icon.get_style_text_font(0), 0, 0, 32767, lv.TEXT_FLAG.NONE)
        self.assertTrue(icon.get_content_width() >= bounds.x)
        self.assertTrue(get_widget_coords(icon)["x2"] < get_widget_coords(icon.get_parent().get_child(1))["x1"])

    def test_explicit_images(self):
        app = AppManager.get(SETTINGS)
        descriptor = lv.image_dsc_t({"data_size": len(app.icon_data), "data": app.icon_data})
        for source in ("M:" + app.icon_path, descriptor):
            icon = self.render(icon=source)
            self.assertTrue(isinstance(icon, lv.image))
            self.assertTrue(icon.get_scale() > 0)

    def test_invalid_path_uses_sender_or_bell(self):
        missing = "M:apps/missing/icon_64x64.png"
        self.assertTrue(isinstance(self.render(icon=missing, app_fullname=SETTINGS), lv.image))
        self.assertEqual(self.render(icon=missing).get_text(), lv.SYMBOL.BELL)

    def test_unknown_or_system_sender(self):
        for sender in (None, "com.example.uninstalled"):
            self.assertEqual(self.render(app_fullname=sender).get_text(), lv.SYMBOL.BELL)

    def test_unavailable_icon_data(self):
        app = AppManager.get(SETTINGS)
        saved = app.icon_data
        try:
            for data in (None, b"not an image"):
                app.icon_data = data
                self.assertEqual(self.render(app_fullname=SETTINGS).get_text(), lv.SYMBOL.BELL)
        finally:
            app.icon_data = saved
