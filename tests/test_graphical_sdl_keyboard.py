"""The desktop keyboard reports every key that is down, not just the last one.

A game holds forward and taps turn: if ``held_keys()`` only knew the most recent
key, the turn would look like a release of the key before it and the player
would stop walking (in Doom, left/right "breaks" going forward).

The arrows are also the OS's, not the focused widget's (they move the focus,
ESC goes back, HOME opens the drawer), so these tests check that one press is
one navigation step - the rule the badge keypad drivers follow.
"""

import sys
import unittest

import lvgl as lv

import mpos.ui
import mpos.ui.focus_direction
if sys.platform != "esp32":
    from drivers.indev.sdl_keyboard import (
        KEY_DOWN, KEY_LEFT, KEY_RIGHT, KEY_UP, MposSDLKeyboard)


class _Data:
    """What the indev read callback fills in."""

    def __init__(self):
        self.key = -1
        self.state = lv.INDEV_STATE.RELEASED


class _KeyboardTestCase(unittest.TestCase):

    def setUp(self):
        if sys.platform == "esp32":
            self.skipTest("needs the desktop SDL keyboard driver")
        self.keyboard = MposSDLKeyboard()
        # The driver schedules a follow-up read; these tests drive it by hand.
        self.keyboard._schedule_read = lambda: None
        # The arrow/back/home hook moves the real focus. Record the focus moves
        # on the one place they all go through, so the tests check the driver's
        # own press-edge rule and not a stub of it.
        self.moves = []
        self._real_move = mpos.ui.focus_direction.move_focus_direction
        mpos.ui.focus_direction.move_focus_direction = self.moves.append

    def tearDown(self):
        mpos.ui.focus_direction.move_focus_direction = self._real_move
        self.keyboard.enable(False)

    def press(self, key):
        self.keyboard._keypad_cb(None, 1, key, 0)

    def release(self, key):
        self.keyboard._keypad_cb(None, 0, key, 0)

    def read(self):
        data = _Data()
        self.keyboard._read(None, data)
        return data

    def drain(self, count):
        return [self.read() for _ in range(count)]


class TestTheDesktopKeyboardReportsEveryKeyDown(_KeyboardTestCase):

    def test_a_key_pressed_while_another_is_held_gets_its_own_edge(self):
        # LVGL reports a key only when the indev goes from released to
        # pressed, so a second key pressed while one is held needs the held
        # key's release first - otherwise the turn waits for the OS repeat,
        # about a second later (walk forward, then turn).
        self.press(KEY_UP)
        first = self.read()
        self.assertEqual(first.state, lv.INDEV_STATE.PRESSED)
        self.assertEqual(first.key, lv.KEY.UP)

        self.press(KEY_LEFT)
        held = self.read()
        self.assertEqual(held.state, lv.INDEV_STATE.RELEASED,
                         "the held key has to be released for LVGL")
        self.assertEqual(held.key, lv.KEY.UP)

        turned = self.read()
        self.assertEqual(turned.state, lv.INDEV_STATE.PRESSED)
        self.assertEqual(turned.key, lv.KEY.LEFT)

    def test_two_quick_presses_are_both_delivered(self):
        # Walk forward and turn in one input read (a fast player, or a key
        # repeat): LVGL can only take one key per read, so the driver queues
        # them and hands them over one at a time, in order.
        self.press(KEY_UP)
        self.press(KEY_LEFT)
        first, held, turned = self.drain(3)
        self.assertEqual((first.state, first.key),
                         (lv.INDEV_STATE.PRESSED, lv.KEY.UP))
        self.assertEqual((held.state, held.key),
                         (lv.INDEV_STATE.RELEASED, lv.KEY.UP))
        self.assertEqual((turned.state, turned.key),
                         (lv.INDEV_STATE.PRESSED, lv.KEY.LEFT))

    def test_a_lone_key_is_pressed_once(self):
        self.press(KEY_LEFT)
        first = self.read()
        self.assertEqual((first.state, first.key),
                         (lv.INDEV_STATE.PRESSED, lv.KEY.LEFT))
        again = self.read()
        self.assertEqual((again.state, again.key),
                         (lv.INDEV_STATE.PRESSED, lv.KEY.LEFT))

    def test_releasing_a_key_is_passed_through(self):
        self.press(KEY_UP)
        self.read()
        self.release(KEY_UP)
        up = self.read()
        self.assertEqual((up.state, up.key),
                         (lv.INDEV_STATE.RELEASED, lv.KEY.UP))

    def test_one_key_is_reported(self):
        self.press(KEY_UP)
        self.assertEqual(self.keyboard.held_keys(), (lv.KEY.UP,))

    def test_walking_survives_turning(self):
        self.press(KEY_UP)
        self.press(KEY_LEFT)
        down = self.keyboard.held_keys()
        self.assertEqual(len(down), 2)
        self.assertTrue(lv.KEY.UP in down)
        self.assertTrue(lv.KEY.LEFT in down)
        # Letting go of the turn leaves forward down: this is the bug where
        # turning stopped the player.
        self.release(KEY_LEFT)
        self.assertEqual(self.keyboard.held_keys(), (lv.KEY.UP,))

    def test_releasing_the_last_key_leaves_nothing_down(self):
        self.press(KEY_UP)
        self.press(KEY_RIGHT)
        self.release(KEY_UP)
        self.release(KEY_RIGHT)
        self.assertEqual(self.keyboard.held_keys(), ())

    def test_a_repeat_of_a_held_key_is_one_entry(self):
        self.press(KEY_UP)
        self.press(KEY_UP)
        self.assertEqual(self.keyboard.held_keys(), (lv.KEY.UP,))


class TestTheDesktopKeyboardMovesTheFocusOncePerPress(_KeyboardTestCase):
    """One press is one focus move, however long the key is held.

    The board used to read the key's *state* on every LVGL read, so how far one
    Down press moved depended on how many reads landed while the key was down:
    a quick tap could do nothing (the release arrived before the read) or move
    two rows (a repeat landed). The badge keypad drivers fire their navigation
    hook on the press edge of a queued event, and this is the same rule.
    """

    def test_a_tap_moves_the_focus_once(self):
        # Press and release arrive before the first read: still one move.
        self.press(KEY_DOWN)
        self.release(KEY_DOWN)
        self.drain(2)
        self.assertEqual(self.moves, [180])

    def test_the_release_does_not_move_the_focus(self):
        self.press(KEY_DOWN)
        self.read()
        self.release(KEY_DOWN)
        self.read()
        self.assertEqual(self.moves, [180])

    def test_a_repeat_is_another_press(self):
        # SDL repeats a key that stays down; holding a direction has to keep
        # moving rather than stopping after the first row.
        self.press(KEY_DOWN)
        self.read()
        self.press(KEY_DOWN)
        self.press(KEY_DOWN)
        self.drain(4)
        self.assertEqual(self.moves, [180, 180, 180])

    def test_a_second_key_pressed_while_one_is_held_moves_the_focus(self):
        # Walk forward and turn: the turn's press has to reach the app even
        # though the indev is already pressed.
        self.press(KEY_UP)
        self.read()
        self.press(KEY_LEFT)
        events = self.drain(2)
        self.assertEqual(
            [(data.state, data.key) for data in events],
            [(lv.INDEV_STATE.RELEASED, lv.KEY.UP),
             (lv.INDEV_STATE.PRESSED, lv.KEY.LEFT)])
        self.assertEqual(self.moves, [0, 270])

    def test_the_four_arrows_move_the_focus_in_their_own_direction(self):
        for key, angle in ((KEY_UP, 0), (KEY_RIGHT, 90),
                           (KEY_DOWN, 180), (KEY_LEFT, 270)):
            self.press(key)
            self.release(key)
            self.drain(2)
            self.assertEqual(self.moves[-1], angle)


if __name__ == "__main__":
    unittest.main()
