"""
test_graphical_keyboard_cursor.py - MposKeyboard must type and delete at the
textarea's cursor, not at the end of the text.

Issue #409: the keyboard rebuilt the whole text for every key, so after a tap
in the middle of a text, characters were added at the end and backspace
deleted the last character. The cursor jumped to the end as well.

Usage:
    python3 scripts/test_runner.py tests/test_graphical_keyboard_cursor.py
"""

import unittest

import lvgl as lv

from mpos.ui.testing import KeyboardTestCase, get_widget_coords


class TestKeyboardCursor(KeyboardTestCase):

    def _scene(self, text, cursor=None):
        self.create_keyboard_scene(initial_text=text, textarea_width=280, textarea_height=40)
        if cursor is not None:
            self.textarea.set_cursor_pos(cursor)

    def _assert_text_and_cursor(self, text, cursor):
        self.assertTextareaText(text)
        self.assertEqual(self.textarea.get_cursor_pos(), cursor)

    def _tap_before_char(self, index):
        """Tap just right of where the character at `index` starts."""
        pos = lv.point_t()
        label = self.textarea.get_label()
        label.get_letter_pos(index, pos)
        coords = get_widget_coords(label)
        line_height = label.get_style_text_font(lv.PART.MAIN).get_line_height()
        self.simulate_click(coords["x1"] + pos.x + 1, coords["y1"] + pos.y + line_height // 2)

    def test_characters_are_inserted_at_the_cursor(self):
        self._scene("hello world", cursor=5)
        self.assertTrue(self.type_text("xyz"))
        self._assert_text_and_cursor("helloxyz world", 8)

    def test_space_is_inserted_at_the_cursor(self):
        self._scene("helloworld", cursor=5)
        self.assertTrue(self.click_keyboard_button(" "))
        self._assert_text_and_cursor("hello world", 6)

    def test_backspace_deletes_before_the_cursor(self):
        self._scene("hello world", cursor=5)
        self.assertTrue(self.click_keyboard_button(lv.SYMBOL.BACKSPACE))
        self._assert_text_and_cursor("hell world", 4)

    def test_backspace_at_the_start_deletes_nothing(self):
        self._scene("hello", cursor=0)
        self.assertTrue(self.click_keyboard_button(lv.SYMBOL.BACKSPACE))
        self._assert_text_and_cursor("hello", 0)

    def test_newline_is_inserted_at_the_cursor(self):
        self._scene("hello world")
        self.textarea.set_one_line(False)
        self.keyboard.set_textarea(self.textarea)
        self.textarea.set_cursor_pos(5)
        self.assertTrue(self.click_keyboard_button(lv.SYMBOL.NEW_LINE))
        self._assert_text_and_cursor("hello\n world", 6)

    def test_emoji_is_inserted_and_deleted_as_one_character(self):
        self._scene("ab", cursor=1)
        self.keyboard.set_mode(self.keyboard.MODE_SPECIALS)
        self.assertTrue(self.click_keyboard_button("\U0001f642"))
        self._assert_text_and_cursor("a\U0001f642b", 2)
        self.assertTrue(self.click_keyboard_button(lv.SYMBOL.BACKSPACE))
        self._assert_text_and_cursor("ab", 1)

    def test_text_set_by_the_app_is_continued_at_the_end(self):
        self._scene("hello")
        self.assertTrue(self.type_text("x"))
        self._assert_text_and_cursor("hellox", 6)
        self.assertTrue(self.click_keyboard_button(lv.SYMBOL.BACKSPACE))
        self._assert_text_and_cursor("hello", 5)

    def test_password_is_edited_at_the_cursor(self):
        self._scene("")
        self.textarea.set_password_mode(True)
        self.textarea.set_text("secret")
        self.textarea.set_cursor_pos(3)
        self.assertTrue(self.type_text("x"))
        self._assert_text_and_cursor("secxret", 4)
        self.assertTrue(self.click_keyboard_button(lv.SYMBOL.BACKSPACE))
        self._assert_text_and_cursor("secret", 3)

    def test_full_textarea_keeps_its_text(self):
        self._scene("")
        self.textarea.set_max_length(5)
        self.textarea.set_text("hello")
        self.textarea.set_cursor_pos(2)
        self.assertTrue(self.type_text("x"))
        self._assert_text_and_cursor("hello", 2)

    def test_each_key_sends_one_value_changed_event(self):
        self._scene("hello", cursor=2)
        seen = []
        self.textarea.add_event_cb(
            lambda e: seen.append(self.textarea.get_text()), lv.EVENT.VALUE_CHANGED, None
        )
        self.assertTrue(self.type_text("x"))
        self.assertTrue(self.click_keyboard_button(lv.SYMBOL.BACKSPACE))
        self.assertEqual(seen, ["hexllo", "hello"])

    def test_tap_in_the_text_moves_where_the_keyboard_types(self):
        self._scene("hello world")
        self._tap_before_char(6)
        self.assertEqual(self.textarea.get_cursor_pos(), 6)
        self.assertTrue(self.type_text("x"))
        self._assert_text_and_cursor("hello xworld", 7)

    def test_tap_right_of_the_text_continues_at_the_end(self):
        self._scene("hello", cursor=2)
        coords = get_widget_coords(self.textarea)
        self.simulate_click(coords["x2"] - 15, coords["center_y"])
        self.assertTrue(self.type_text("x"))
        self._assert_text_and_cursor("hellox", 6)

    def test_tap_below_the_text_continues_at_the_end(self):
        self._scene("hello\nworld")
        self.textarea.set_one_line(False)
        self.textarea.set_height(90)
        self.keyboard.set_textarea(self.textarea)
        self.textarea.set_text("hello\nworld")
        self.textarea.set_cursor_pos(2)
        self.keyboard.add_flag(lv.obj.FLAG.HIDDEN)  # it covers this spot
        self.wait_for_render()
        coords = get_widget_coords(self.textarea)
        self.simulate_click(coords["x1"] + 20, coords["y2"] - 8)
        self.assertTrue(self.type_text("x"))
        self._assert_text_and_cursor("hello\nworldx", 12)

    # The theme draws the cursor only while the textarea is FOCUSED, and the
    # keyboard takes the focus when it opens.

    def _cursor_is_visible(self, textarea):
        return textarea.has_state(lv.STATE.FOCUSED)

    def test_cursor_is_visible_while_the_keyboard_is_open(self):
        self._scene("hello world")
        self._tap_before_char(6)
        self.wait_for_render(20)
        self.assertTrue(self.keyboard.has_state(lv.STATE.FOCUSED))
        self.assertTrue(self._cursor_is_visible(self.textarea))
        self.assertTrue(self.type_text("x"))
        self.assertTrue(self._cursor_is_visible(self.textarea))

    def test_cursor_is_hidden_when_something_else_gets_the_focus(self):
        self._scene("hello")
        button = lv.button(self.screen)
        self.keyboard.show_keyboard()
        self.assertTrue(self._cursor_is_visible(self.textarea))
        lv.group_focus_obj(button)
        self.assertFalse(self._cursor_is_visible(self.textarea))

    def test_cursor_moves_along_to_another_textarea(self):
        self._scene("first")
        first = self.textarea
        second = lv.textarea(self.screen)
        self.keyboard.show_keyboard()
        self.keyboard.set_textarea(second)
        self.assertFalse(self._cursor_is_visible(first))
        self.assertTrue(self._cursor_is_visible(second))

    def test_deleted_textarea_does_not_break_the_keyboard(self):
        self._scene("first")
        button = lv.button(self.screen)
        self.keyboard.show_keyboard()
        self.textarea.delete()
        lv.group_focus_obj(button)
        lv.group_focus_obj(self.keyboard._keyboard)
        self.textarea = lv.textarea(self.screen)
        self.keyboard.set_textarea(self.textarea)
        self.assertTrue(self.type_text("x"))
        self._assert_text_and_cursor("x", 1)


if __name__ == "__main__":
    unittest.main()
