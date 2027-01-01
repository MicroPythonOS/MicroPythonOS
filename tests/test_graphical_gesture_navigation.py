"""Tests for the OS edge swipes and the per-activity opt-out.

The two strips live in ``lv.layer_top()`` so they win the hit test over the
activity's screen. Suppressing them is therefore not a matter of ignoring the
event: they have to leave the hit test, or the touches never reach the game.
"""

import unittest

import lvgl as lv

import mpos.ui.gesture_navigation as gestures
import mpos.ui.view as view


class TestSystemGestures(unittest.TestCase):

    def setUp(self):
        self.saved = (gestures.back_rect, gestures.backbutton,
                      gestures.top_rect, gestures.downbutton,
                      gestures.system_gestures_enabled, gestures.back_swipe_percent)
        gestures.handle_back_swipe()
        gestures.handle_top_swipe()
        gestures.set_system_gestures_enabled(True)

    def tearDown(self):
        gestures._delete_gesture_objects(gestures.back_rect, gestures.backbutton)
        gestures._delete_gesture_objects(gestures.top_rect, gestures.downbutton)
        (gestures.back_rect, gestures.backbutton,
         gestures.top_rect, gestures.downbutton,
         gestures.system_gestures_enabled, gestures.back_swipe_percent) = self.saved

    def _hit(self, x, y):
        top = lv.layer_top()
        top.update_layout()
        return lv.indev_search_obj(top, lv.point_t({"x": x, "y": y}))

    def test_disabling_removes_both_strips_from_the_hit_test(self):
        self.assertIs(self._hit(5, 100), gestures.back_rect)
        self.assertIs(self._hit(5, 10), gestures.top_rect)

        gestures.set_system_gestures_enabled(False)

        self.assertFalse(gestures.back_rect.has_flag(lv.obj.FLAG.CLICKABLE))
        self.assertFalse(gestures.top_rect.has_flag(lv.obj.FLAG.CLICKABLE))
        self.assertTrue(gestures.back_rect.has_flag(lv.obj.FLAG.HIDDEN))
        self.assertTrue(gestures.top_rect.has_flag(lv.obj.FLAG.HIDDEN))
        self.assertIsNone(self._hit(5, 100))
        self.assertIsNone(self._hit(5, 10))

    def test_enabling_puts_them_back(self):
        gestures.set_system_gestures_enabled(False)
        gestures.set_system_gestures_enabled(True)

        self.assertTrue(gestures.back_rect.has_flag(lv.obj.FLAG.CLICKABLE))
        self.assertFalse(gestures.back_rect.has_flag(lv.obj.FLAG.HIDDEN))
        self.assertIs(self._hit(5, 100), gestures.back_rect)
        self.assertIs(self._hit(5, 10), gestures.top_rect)

    def test_strips_created_while_disabled_stay_out_of_the_hit_test(self):
        # The display switch path recreates them, so creation has to honor the
        # current state instead of assuming gestures are on.
        gestures.set_system_gestures_enabled(False)
        gestures.handle_back_swipe()
        gestures.handle_top_swipe()

        self.assertFalse(gestures.back_rect.has_flag(lv.obj.FLAG.CLICKABLE))
        self.assertTrue(gestures.top_rect.has_flag(lv.obj.FLAG.HIDDEN))
        self.assertIsNone(self._hit(5, 100))

    def test_the_foreground_activity_decides(self):
        class _Immersive:
            system_gestures_enabled = False

        class _Normal:
            pass

        saved_stack = view.screen_stack
        try:
            for activity, enabled in (
                    (_Immersive(), False),
                    (_Normal(), True),
                    (None, True)):
                view.screen_stack = [] if activity is None else [
                    (activity, None, None, None)]
                view._apply_system_gestures()
                self.assertEqual(
                    gestures.system_gestures_enabled, enabled,
                    "wrong state for %r" % (activity,))
        finally:
            view.screen_stack = saved_stack

    def _drag_back(self, points):
        from mpos.ui import testing
        self.assertIs(self._hit(5, 100), gestures.back_rect)
        testing._ensure_touch_indev()
        original = gestures.back_screen
        hits = []
        visible = []
        try:
            gestures.back_screen = lambda: hits.append(True)
            testing._touch_pressed = True
            for x, y in [(5, 100)] + points:
                testing._touch_x = x
                testing._touch_y = y
                testing._touch_indev.read()
                visible.append(not gestures.backbutton.has_flag(lv.obj.FLAG.HIDDEN))
        finally:
            testing._touch_pressed = False
            testing._touch_indev.read()
            testing._touch_indev.read()
            gestures.back_screen = original
        self.assertTrue(gestures.backbutton.has_flag(lv.obj.FLAG.HIDDEN))
        return visible[1:], len(hits)

    def test_arrow_matches_back_distance_and_cancels_on_retreat(self):
        gestures.set_back_swipe_percent("10")
        distance = (gestures.DisplayMetrics.width() + 9) // 10
        short = (5 + distance - 1, 100)
        ready = (5 + distance, 100)
        self.assertEqual(self._drag_back([short, ready, short]), ([False, True, False], 0))
        self.assertEqual(self._drag_back([ready]), ([True], 1))
        self.assertEqual(self._drag_back([(ready[0], 101 + distance)]), ([False], 0))

    def test_back_distance_changes_immediately_and_invalid_value_resets(self):
        distance = (gestures.DisplayMetrics.width() + 4) // 5
        gestures.set_back_swipe_percent("20")
        self.assertEqual(self._drag_back([(4 + distance, 100), (5 + distance, 100)]),
                         ([False, True], 1))
        gestures.set_back_swipe_percent("0")
        self.assertEqual(gestures.back_swipe_percent, 10)
