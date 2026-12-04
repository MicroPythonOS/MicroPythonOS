"""
Graphical test: the Camera settings screen keeps its Erase, Cancel and Save
buttons on screen on every tab, however many settings a tab holds, so they
can be tapped without scrolling first. On a keypad the focus still reaches
them straight after the Basic tab's settings, before the other tabs'.
"""

import unittest

import lvgl as lv

import mpos.ui
from mpos import Intent, SharedPreferences, wait_for_render
from mpos.activity_navigator import ActivityNavigator
from mpos.ui.camera_settings import CameraSettingsActivity


def _buttons_with_text(obj, text, found):
    if isinstance(obj, lv.button):
        for i in range(obj.get_child_count()):
            child = obj.get_child(i)
            if isinstance(child, lv.label) and child.get_text() == text:
                found.append(obj)
    for i in range(obj.get_child_count()):
        _buttons_with_text(obj.get_child(i), text, found)
    return found


def _area(obj):
    area = lv.area_t()
    obj.get_coords(area)
    return area


def _fully_visible(obj):
    if obj.has_flag(lv.obj.FLAG.HIDDEN):
        return False
    area = _area(obj)
    parent = obj.get_parent()
    while parent:
        if parent.has_flag(lv.obj.FLAG.HIDDEN):
            return False
        outer = _area(parent)
        if area.x1 < outer.x1 or area.y1 < outer.y1 or area.x2 > outer.x2 or area.y2 > outer.y2:
            return False
        parent = parent.get_parent()
    return True


class TestCameraSettingsButtonsOnScreen(unittest.TestCase):

    def setUp(self):
        self._to_launcher()

    def tearDown(self):
        self._to_launcher()

    def _to_launcher(self):
        for _ in range(10):
            if len(mpos.ui.screen_stack) <= 1:
                break
            mpos.ui.back_screen()
            wait_for_render(5)

    def _open(self, scanqr_mode):
        prefs = SharedPreferences("com.micropythonos.test.camerasettingslayout")
        intent = Intent(activity_class=CameraSettingsActivity, extras={"prefs": prefs, "scanqr_mode": scanqr_mode})
        ActivityNavigator.startActivity(intent)
        wait_for_render(10)
        activity = mpos.ui.screen_stack[-1][0]
        self.assertIsInstance(activity, CameraSettingsActivity)
        return activity

    def _find_tabview(self, obj):
        if isinstance(obj, lv.tabview):
            return obj
        for i in range(obj.get_child_count()):
            found = self._find_tabview(obj.get_child(i))
            if found:
                return found
        return None

    def _check_every_tab(self, save_text):
        screen = lv.screen_active()
        tabview = self._find_tabview(screen)
        self.assertIsNotNone(tabview)
        for tab in range(tabview.get_tab_count()):
            tabview.set_active(tab, False)
            wait_for_render(5)
            for text in ("Erase", "Cancel", save_text):
                visible = [b for b in _buttons_with_text(screen, text, []) if _fully_visible(b)]
                self.assertEqual(len(visible), 1, "%s button not on screen on tab %d" % (text, tab))

    def test_buttons_on_screen_on_every_tab(self):
        self._open(False)
        self._check_every_tab("Save")

    def test_buttons_on_screen_in_scanqr_mode(self):
        self._open(True)
        self._check_every_tab("Save QR tweaks")

    def test_focus_reaches_the_buttons_after_the_basic_tab(self):
        activity = self._open(False)
        group = lv.group_get_default()
        order = [group.get_obj_by_index(i) for i in range(group.get_obj_count())]

        def position(widget):
            for i, candidate in enumerate(order):
                if candidate is widget:
                    return i
            self.fail("widget is not in the focus group")

        screen = lv.screen_active()
        last_basic = position(activity.ui_controls["vflip"])
        erase = position(_buttons_with_text(screen, "Erase", [])[0])
        save = position(_buttons_with_text(screen, "Save", [])[0])
        first_advanced = position(activity.ui_controls["exposure_ctrl"])
        self.assertTrue(last_basic < erase < save < first_advanced)
