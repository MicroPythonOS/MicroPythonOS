import unittest

from mpos.ui.input_manager import InputManager


class TestInputManagerHapticFeedback(unittest.TestCase):

    def setUp(self):
        InputManager._has_haptic_feedback = False

    def test_has_haptic_feedback_initially_false(self):
        self.assertFalse(InputManager.has_haptic_feedback())

    def test_has_haptic_feedback_after_set_touch_feedback_cb(self):
        InputManager.set_touch_feedback_cb(lambda e: None)
        self.assertTrue(InputManager.has_haptic_feedback())

    def test_has_haptic_feedback_stays_true_after_multiple_calls(self):
        InputManager.set_touch_feedback_cb(lambda e: None)
        InputManager.set_touch_feedback_cb(lambda e: None)
        self.assertTrue(InputManager.has_haptic_feedback())


class _FakeKeypad:
    pass


class TestInputManagerButtonKeys(unittest.TestCase):
    """What the board says its buttons can send, for a game's control map."""

    def setUp(self):
        self.saved_keys = InputManager._button_keys
        self.saved_indevs = list(InputManager._registered_indevs)
        InputManager._button_keys = None
        del InputManager._registered_indevs[:]

    def tearDown(self):
        InputManager._button_keys = self.saved_keys
        InputManager._registered_indevs[:] = self.saved_indevs

    def test_an_undeclared_board_says_nothing(self):
        InputManager.register_indev(_FakeKeypad())
        self.assertIsNone(InputManager.button_keys())

    def test_a_board_declaration_keeps_every_keypad(self):
        # The fri3d 2026 registers its expander and the START button as two
        # indevs; a game has to see both sets.
        InputManager.register_indev(_FakeKeypad(), button_keys=(0x0D, 0x1B))
        InputManager.register_indev(_FakeKeypad(), button_keys=(0x17,))
        self.assertEqual(InputManager.button_keys(), (0x0D, 0x1B, 0x17))

    def test_the_same_key_from_two_keypads_appears_once(self):
        InputManager.register_indev(_FakeKeypad(), button_keys=(0x0D,))
        InputManager.register_indev(_FakeKeypad(), button_keys=(0x0D, 0x1B))
        self.assertEqual(InputManager.button_keys(), (0x0D, 0x1B))

    def test_a_pointer_declares_nothing(self):
        InputManager.register_indev(_FakeKeypad())
        InputManager.register_indev(_FakeKeypad(), button_keys=(0x1B,))
        self.assertEqual(InputManager.button_keys(), (0x1B,))


if __name__ == "__main__":
    unittest.main()
