"""A key pressed on one screen must not click the next one.

LVGL sends a key's CLICKED to whichever object is focused when the *release*
arrives. An activity can change between the press and the release - a game
quitting from its own menu, a dialog answered with ENTER - and then that object
belongs to the new screen: the launcher starts the app that happens to be
focused, without anybody having pressed ENTER on it. The framework swallows the
rest of such a press (mpos.ui.view), and these tests drive a real keypad indev
through both halves of it.
"""

import lvgl as lv

from mpos import InputManager
from mpos.ui import view
from mpos.ui.testing import GraphicalTestCase


class _Activity:
    """Enough of an Activity for setContentView(); no transition animation."""

    screen_transition_ms = 0

    def onStart(self, screen):
        pass

    def onResume(self, screen):
        pass

    def onStop(self, screen):
        pass

    def onPause(self, screen):
        pass

    def onDestroy(self, screen):
        pass


class TestAKeyReleaseDoesNotClickTheNextScreen(GraphicalTestCase):

    def setUp(self):
        super().setUp()
        # A keypad the test steers by hand: no read timer, one read per call.
        self.pressed = False
        self.key = lv.KEY.ENTER
        self.indev = lv.indev_create()
        self.indev.set_type(lv.INDEV_TYPE.KEYPAD)
        self.indev.set_read_cb(self._read_key)
        self.indev.set_display(lv.display_get_default())
        # Only the test's own reads run, so a press and a release cannot land
        # in the same pass by themselves.
        timer = self.indev.get_read_timer()
        if timer is not None:
            timer.delete()
        group = lv.group_get_default()
        self.indev.set_group(group)
        self.indev.enable(True)
        InputManager.register_indev(self.indev)
        self._real_stack = view.screen_stack[:]

    def tearDown(self):
        InputManager.unregister_indev(self.indev)
        view.screen_stack[:] = self._real_stack
        super().tearDown()

    def _read_key(self, indev, data):
        data.key = self.key
        data.state = (lv.INDEV_STATE.PRESSED if self.pressed
                      else lv.INDEV_STATE.RELEASED)

    def _read(self):
        self.indev.read()
        self.wait_for_render()

    def _press(self):
        self.pressed = True
        self._read()

    def _release(self):
        self.pressed = False
        self._read()

    def _button(self, screen, text, clicks):
        button = lv.button(screen)
        button.set_size(100, 40)
        button.set_pos(10, 10)
        label = lv.label(button)
        label.set_text(text)
        button.add_event_cb(
            lambda event: clicks.append(text), lv.EVENT.CLICKED, None)
        lv.group_get_default().add_obj(button)
        lv.group_focus_obj(button)
        self.wait_for_render()
        return button

    def test_the_release_after_a_screen_change_is_swallowed(self):
        clicks = []
        self._button(self.screen, "first", clicks)
        self._press()

        # The activity changes while the key is still down: its menu quit, its
        # dialog closed. The new screen's focusable object is a button nobody
        # has pressed.
        next_screen = lv.obj()
        self._button(next_screen, "second", clicks)
        view.setContentView(_Activity(), next_screen)
        self.wait_for_render()

        self._release()
        self.assertEqual(clicks, [],
                         "a release clicked the screen it did not press")

        # The next real press and release still work: one swallowed release
        # must not swallow a key from then on.
        self._press()
        self._release()
        self.assertEqual(clicks, ["second"])

    def test_a_release_on_its_own_screen_still_clicks(self):
        clicks = []
        self._button(self.screen, "only", clicks)
        self._press()
        self._release()
        self.assertEqual(clicks, ["only"])

    def test_a_press_after_a_screen_change_is_delivered(self):
        # Nothing was down when the activity changed, so the next key is a
        # normal press - swallowing it would make the UI feel dead.
        clicks = []
        self._button(self.screen, "first", clicks)
        next_screen = lv.obj()
        self._button(next_screen, "second", clicks)
        view.setContentView(_Activity(), next_screen)
        self.wait_for_render()

        self._press()
        self._release()
        self.assertEqual(clicks, ["second"])


if __name__ == "__main__":
    import unittest
    unittest.main()
