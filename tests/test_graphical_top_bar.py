"""
Graphical tests for the TopBar API.

Covers:
- Replacing, hiding and restoring the temperature and notification slots
- Adding, ordering and removing app items, without overlap
- Calls made before the bar exists
"""

import sys
import unittest

import lvgl as lv

from mpos import AppManager, Notification, NotificationManager, TopBar, get_widget_coords, wait_for_render, wait_for_widget
from mpos.ui import topmenu

sys.path.append("tests")
from _mpos_device_unittest import patch_unittest_main

patch_unittest_main()

APP_A = "com.example.a"
APP_B = "com.example.b"


def _is_hidden(widget):
    return widget.has_flag(lv.obj.FLAG.HIDDEN)


class TestTopBar(unittest.TestCase):

    def setUp(self):
        AppManager.start_app("com.micropythonos.launcher")
        topmenu.open_bar()
        NotificationManager.cancel_all()
        wait_for_render()

    def tearDown(self):
        for slot in (TopBar.NOTIFICATIONS, TopBar.TEMPERATURE):
            TopBar.set_provider(slot, None)
            TopBar.set_visible(slot, True)
        TopBar.remove_item(APP_A)
        TopBar.remove_item(APP_B)
        NotificationManager.cancel_all()

    def _notify(self):
        NotificationManager.notify(
            Notification(notification_id="top.bar.test", icon=lv.SYMBOL.BELL, title="Test", text="Test")
        )

    def _add_label(self, app_fullname, text, order=0):
        label = lv.label(TopBar.add_item(app_fullname, order=order))
        label.set_text(text)
        return label

    def test_labels_and_timers_are_reachable(self):
        self.assertIn(":", TopBar.time_label.get_text())
        self.assertIn("°C", TopBar.temp_label.get_text())
        self.assertIsNotNone(TopBar.time_timer)
        self.assertIsNotNone(TopBar.temp_timer)

    def test_temperature_provider(self):
        TopBar.set_provider(TopBar.TEMPERATURE, lambda: "27°F")
        self.assertEqual(TopBar.temp_label.get_text(), "27°F")
        TopBar.set_provider(TopBar.TEMPERATURE, None)
        self.assertIn("°C", TopBar.temp_label.get_text())

    def test_provider_is_called_by_the_timer(self):
        texts = ["first", "second"]
        TopBar.set_provider(TopBar.TEMPERATURE, lambda: texts.pop(0) if len(texts) > 1 else texts[0])
        self.assertEqual(TopBar.temp_label.get_text(), "first")
        self.assertTrue(
            wait_for_widget(lambda: TopBar.temp_label.get_text() == "second" or None, timeout=6)
        )

    def test_provider_returning_none_hides_the_slot(self):
        TopBar.set_provider(TopBar.TEMPERATURE, lambda: None)
        self.assertTrue(_is_hidden(TopBar.temp_label))

    def test_failing_provider_hides_the_slot(self):
        def fail():
            raise OSError("no data")
        TopBar.set_provider(TopBar.TEMPERATURE, fail)
        self.assertTrue(_is_hidden(TopBar.temp_label))
        TopBar.set_provider(TopBar.TEMPERATURE, None)
        self.assertFalse(_is_hidden(TopBar.temp_label))

    def test_hide_temperature(self):
        TopBar.set_visible(TopBar.TEMPERATURE, False)
        self.assertTrue(_is_hidden(TopBar.temp_label))
        TopBar.set_visible(TopBar.TEMPERATURE, True)
        self.assertFalse(_is_hidden(TopBar.temp_label))

    def test_bell_follows_notifications(self):
        bell = topmenu.notification_icon_label
        self.assertTrue(_is_hidden(bell))
        self._notify()
        self.assertFalse(_is_hidden(bell))
        self.assertEqual(bell.get_text(), lv.SYMBOL.BELL)
        NotificationManager.cancel_all()
        self.assertTrue(_is_hidden(bell))

    def test_hidden_bell_stays_hidden(self):
        TopBar.set_visible(TopBar.NOTIFICATIONS, False)
        self._notify()
        self.assertTrue(_is_hidden(topmenu.notification_icon_label))
        TopBar.set_visible(TopBar.NOTIFICATIONS, True)
        self.assertFalse(_is_hidden(topmenu.notification_icon_label))

    def test_notifications_provider(self):
        TopBar.set_provider(TopBar.NOTIFICATIONS, lambda: "MST")
        self._notify()
        self.assertEqual(topmenu.notification_icon_label.get_text(), "MST")
        NotificationManager.cancel_all()
        self.assertFalse(_is_hidden(topmenu.notification_icon_label))

    def test_unknown_slot(self):
        for call in (
            lambda: TopBar.set_visible("clock", False),
            lambda: TopBar.set_provider("clock", None),
        ):
            with self.assertRaises(ValueError):
                call()

    def test_items_follow_order_and_do_not_overlap(self):
        TopBar.set_provider(TopBar.TEMPERATURE, lambda: "-27°F")
        self._notify()
        label_b = self._add_label(APP_B, "B", order=20)
        label_a = self._add_label(APP_A, "A", order=10)
        wait_for_render()
        widgets = [TopBar.time_label, topmenu.notification_icon_label, TopBar.temp_label, label_a, label_b]
        coords = [get_widget_coords(widget) for widget in widgets]
        for left, right in zip(coords, coords[1:]):
            self.assertTrue(left["x2"] < right["x1"], f"{left} overlaps {right}")

    def test_add_item_again_replaces_it(self):
        row = TopBar.temp_label.get_parent()
        count = row.get_child_count()
        self._add_label(APP_A, "old")
        self._add_label(APP_A, "new")
        self.assertEqual(row.get_child_count(), count + 1)
        TopBar.remove_item(APP_A)
        self.assertEqual(row.get_child_count(), count)
        TopBar.remove_item(APP_A)

    def test_items_do_not_take_touches(self):
        self.assertFalse(TopBar.add_item(APP_A).has_flag(lv.obj.FLAG.CLICKABLE))

    def test_calls_before_the_bar_exists(self):
        state = (TopBar._left_row, TopBar._labels, TopBar._default_providers)
        TopBar._left_row = None
        TopBar._labels = {}
        added = []

        def fail():
            raise OSError("callback failed")

        try:
            TopBar.set_provider(TopBar.TEMPERATURE, lambda: "queued")
            with self.assertRaises(RuntimeError):
                TopBar.add_item(APP_A)
            TopBar.on_ready(fail)
            TopBar.on_ready(lambda: added.append(TopBar.add_item(APP_A)))
            self.assertEqual(added, [])
        finally:
            TopBar._set_ready(*state)
        self.assertEqual(len(added), 1)
        self.assertEqual(TopBar.temp_label.get_text(), "queued")

    def test_on_ready_runs_at_once_when_the_bar_exists(self):
        calls = []
        TopBar.on_ready(lambda: calls.append(1))
        self.assertEqual(calls, [1])


if __name__ == "__main__":
    unittest.main()
