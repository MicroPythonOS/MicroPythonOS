"""
Custom keyboard for MicroPythonOS.

This module provides an enhanced on-screen keyboard with better layout,
more characters (including emoticons), and improved usability compared
to the default LVGL keyboard.

Usage:
    from mpos.ui.keyboard import MposKeyboard

    # Create keyboard
    keyboard = MposKeyboard(parent_obj)
    keyboard.set_textarea(my_textarea)
    keyboard.add_flag(lv.obj.FLAG.HIDDEN) # shows up when textarea is clicked

"""

import logging
import lvgl as lv

from .appearance_manager import AppearanceManager
from .font_manager import FontManager
from .widget_animator import WidgetAnimator

logger = logging.getLogger(__name__)

class MposKeyboard:
    """
    Enhanced keyboard widget with multiple layouts and emoticons.

    Features:
    - Lowercase and uppercase letter modes
    - Numbers and special characters
    - Additional special characters with emoticons
    - Automatic mode switching
    - Compatible with LVGL keyboard API
    """

    # Keyboard layout labels
    LABEL_NUMBERS_SPECIALS = "?123"
    LABEL_SPECIALS = "=\\<"
    LABEL_LETTERS = "Abc"
    LABEL_SPACE = " "

    # Keyboard modes - use USER modes for our API
    # We'll also register to standard modes to catch LVGL's internal switches
    MODE_LOWERCASE = lv.keyboard.MODE.USER_1
    MODE_UPPERCASE = lv.keyboard.MODE.USER_2
    MODE_NUMBERS = lv.keyboard.MODE.USER_3
    MODE_SPECIALS = lv.keyboard.MODE.USER_4

    # Lowercase letters
    _lowercase_map = [
        "q", "w", "e", "r", "t", "y", "u", "i", "o", "p", "\n",
        "a", "s", "d", "f", "g", "h", "j", "k", "l", "\n",
        lv.SYMBOL.UP, "z", "x", "c", "v", "b", "n", "m", lv.SYMBOL.BACKSPACE, "\n",
        LABEL_NUMBERS_SPECIALS, ",", LABEL_SPACE, ".", lv.SYMBOL.OK, lv.SYMBOL.NEW_LINE, None
    ]
    _lowercase_ctrl = [lv.buttonmatrix.CTRL.WIDTH_10] * len(_lowercase_map)
    _lowercase_ctrl[29] = lv.buttonmatrix.CTRL.WIDTH_5 # comma
    _lowercase_ctrl[30] = lv.buttonmatrix.CTRL.WIDTH_15 # space
    _lowercase_ctrl[31] = lv.buttonmatrix.CTRL.WIDTH_5 # dot

    # Uppercase letters
    _uppercase_map = [
        "Q", "W", "E", "R", "T", "Y", "U", "I", "O", "P", "\n",
        "A", "S", "D", "F", "G", "H", "J", "K", "L", "\n",
        lv.SYMBOL.DOWN, "Z", "X", "C", "V", "B", "N", "M", lv.SYMBOL.BACKSPACE, "\n",
        LABEL_NUMBERS_SPECIALS, ",", LABEL_SPACE, ".", lv.SYMBOL.OK, lv.SYMBOL.NEW_LINE, None
    ]
    _uppercase_ctrl = [lv.buttonmatrix.CTRL.WIDTH_10] * len(_uppercase_map)
    _uppercase_ctrl[29] = lv.buttonmatrix.CTRL.WIDTH_5 # comma
    _uppercase_ctrl[30] = lv.buttonmatrix.CTRL.WIDTH_15 # space
    _uppercase_ctrl[31] = lv.buttonmatrix.CTRL.WIDTH_5 # dot

    # Numbers and common special characters
    _numbers_map = [
        "1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "\n",
        "@", "#", "$", "_", "&", "-", "+", "(", ")", "/", "\n",
        LABEL_SPECIALS, "*", "\"", "'", ":", ";", "!", "?", lv.SYMBOL.BACKSPACE, "\n",
        LABEL_LETTERS, ",", LABEL_SPACE, ".", lv.SYMBOL.OK, lv.SYMBOL.NEW_LINE, None
    ]
    _numbers_ctrl = [lv.buttonmatrix.CTRL.WIDTH_10] * len(_numbers_map)
    _numbers_ctrl[30] = lv.buttonmatrix.CTRL.WIDTH_5 # comma
    _numbers_ctrl[31] = lv.buttonmatrix.CTRL.WIDTH_15 # space
    _numbers_ctrl[32] = lv.buttonmatrix.CTRL.WIDTH_5 # dot

    # Additional special characters with emoticons
    _specials_map = [
        "~", "`", "|", "•", "🙂", "😉", "😆", "\n",
        "😒", "😭", "^", "°", "=", "{", "}", "\\", "\n",
        LABEL_NUMBERS_SPECIALS, "%", "😱", "😋", "[", "]", lv.SYMBOL.BACKSPACE, "\n",
        LABEL_LETTERS, "<", LABEL_SPACE, ">", lv.SYMBOL.OK, lv.SYMBOL.NEW_LINE, None
    ]
    _specials_ctrl = [lv.buttonmatrix.CTRL.WIDTH_10] * len(_specials_map)
    _specials_ctrl[15] = lv.buttonmatrix.CTRL.WIDTH_15 # LABEL_NUMBERS_SPECIALS is pretty wide
    _specials_ctrl[23] = lv.buttonmatrix.CTRL.WIDTH_5 # <
    _specials_ctrl[24] = lv.buttonmatrix.CTRL.WIDTH_15 # space
    _specials_ctrl[25] = lv.buttonmatrix.CTRL.WIDTH_5 # >

    # Map modes to their layouts
    mode_info = {
        MODE_LOWERCASE: (_lowercase_map, _lowercase_ctrl),
        MODE_UPPERCASE: (_uppercase_map, _uppercase_ctrl),
        MODE_NUMBERS: (_numbers_map, _numbers_ctrl),
        MODE_SPECIALS: (_specials_map, _specials_ctrl),
    }

    _current_mode = None
    _parent = None # used for scroll_to_y
    _saved_scroll_y = 0
    # Store textarea reference (we DON'T pass it to LVGL to avoid double-typing)
    _textarea = None
    _textarea_emoji_font_applied = False
    # Optional callbacks invoked when the keyboard is shown/hidden.
    _on_show = None
    _on_hide = None

    def __init__(self, parent):
        # Create underlying LVGL keyboard widget
        self._keyboard = lv.keyboard(parent)
        self._parent = parent # store it for later
        # Textareas that already open this keyboard on click, so switching
        # between fields with set_textarea() does not stack handlers.
        self._hooked_textareas = []
        # self._keyboard.set_popovers(True) # disabled for now because they're quite ugly on LVGL 9.3 - maybe better on 9.4?
        keyboard_font = FontManager.getFont(20, emoji=True)
        self._keyboard.set_style_text_font(keyboard_font, lv.PART.MAIN)
        self._keyboard.set_style_text_font(keyboard_font, lv.PART.ITEMS)

        self.set_mode(self.MODE_LOWERCASE)

        # Remove default event handler(s)
        for index in range(self._keyboard.get_event_count()):
            self._keyboard.remove_event(index)
        self._keyboard.add_event_cb(self._handle_events, lv.EVENT.ALL, None)

        # Apply theme fix for light mode visibility
        AppearanceManager.apply_keyboard_fix(self._keyboard)

        # Set good default height
        self._keyboard.set_style_min_height(175, lv.PART.MAIN)

    def _handle_events(self, event):
        code = event.get_code()

        # DEBUG:
        if code == lv.EVENT.READY or code == lv.EVENT.CANCEL:
            self.hide_keyboard()
            return
        if code == lv.EVENT.FOCUSED or code == lv.EVENT.DEFOCUSED:
            self._show_textarea_cursor(code == lv.EVENT.FOCUSED)
            return
        # Process VALUE_CHANGED events for actual typing
        if code != lv.EVENT.VALUE_CHANGED:
            return

        # Get the pressed button and its text
        target_obj=event.get_target_obj() # keyboard
        if not target_obj:
            return
        button = target_obj.get_selected_button()
        if button is None:
            return
        text = target_obj.get_button_text(button)

        # Ignore if no valid button text (can happen during mode switching)
        if text is None:
            return

        # Get current textarea content (from our own reference, not LVGL's)
        ta = self._textarea
        if not ta:
            return

        # Edit at the cursor with the textarea's own functions: set_text() would
        # move the cursor to the end.
        # Handle special keys
        if text == lv.SYMBOL.BACKSPACE:
            # Delete the character before the cursor
            ta.delete_char()
        elif text == lv.SYMBOL.UP:
            # Switch to uppercase
            self.set_mode(self.MODE_UPPERCASE)
            return  # Don't modify text
        elif text == lv.SYMBOL.DOWN or text == self.LABEL_LETTERS:
            # Switch to lowercase
            self.set_mode(self.MODE_LOWERCASE)
            return  # Don't modify text
        elif text == self.LABEL_NUMBERS_SPECIALS:
            # Switch to numbers/specials
            self.set_mode(self.MODE_NUMBERS)
            return  # Don't modify text
        elif text == self.LABEL_SPECIALS:
            # Switch to additional specials
            self.set_mode(self.MODE_SPECIALS)
            return  # Don't modify text
        elif text == self.LABEL_SPACE:
            # Space bar
            ta.add_text(" ")
        elif text ==  lv.SYMBOL.OK:
            self._keyboard.send_event(lv.EVENT.READY, None)
            return
        elif text == lv.SYMBOL.NEW_LINE:
            # Handle newline (only for multi-line textareas)
            if ta.get_one_line():
                # For single-line, trigger READY event
                self._keyboard.send_event(lv.EVENT.READY, None)
                return
            else:
                ta.add_text("\n")
        else:
            # Regular character
            self._ensure_textarea_emoji_font(ta, text)
            ta.add_text(text)

    def _show_textarea_cursor(self, show):
        """
        Show the textarea's cursor while the keyboard has the focus.

        The theme draws the cursor only while the textarea is FOCUSED, and it
        loses that state when the keyboard takes the focus. Without the cursor
        the user cannot see where the keyboard types.
        """
        if self._textarea is None:
            return
        try:
            if show:
                self._textarea.add_state(lv.STATE.FOCUSED)
            else:
                self._textarea.remove_state(lv.STATE.FOCUSED)
        except lv.LvReferenceError:
            pass  # the textarea was deleted before the keyboard

    def _without_newline_key(self, key_map, ctrl_map):
        """
        Return copies of the key/control maps with the bottom-right NEW_LINE
        button removed. Used when the keyboard is attached to a single-line
        textarea.
        """
        key_map = list(key_map)
        ctrl_map = list(ctrl_map)
        # NEW_LINE is always the second-to-last item before the sentinel None.
        if len(key_map) >= 2 and key_map[-2] == lv.SYMBOL.NEW_LINE:
            del key_map[-2]
            del ctrl_map[-2]
        return key_map, ctrl_map

    def _single_line_mode_info(self):
        """Return mode_info maps stripped of the newline key for all modes."""
        return {
            self.MODE_LOWERCASE: self._without_newline_key(self._lowercase_map, self._lowercase_ctrl),
            self.MODE_UPPERCASE: self._without_newline_key(self._uppercase_map, self._uppercase_ctrl),
            self.MODE_NUMBERS: self._without_newline_key(self._numbers_map, self._numbers_ctrl),
            self.MODE_SPECIALS: self._without_newline_key(self._specials_map, self._specials_ctrl),
        }

    def set_textarea(self, textarea, on_show=None, on_hide=None):
        """
        Set the textarea that this keyboard types into.

        IMPORTANT: We store the textarea reference ourselves and DON'T pass
        it to the underlying LVGL keyboard. This prevents LVGL's built-in
        automatic character insertion, which would cause double-character bugs
        (LVGL inserts + our handler inserts = double characters).

        Args:
            textarea: The lv.textarea widget to type into, or None to disconnect
            on_show: Optional callback invoked when the keyboard is shown
            on_hide: Optional callback invoked after the keyboard is hidden
        """
        has_focus = self._keyboard.has_state(lv.STATE.FOCUSED)
        if has_focus:
            self._show_textarea_cursor(False)
        self._textarea = textarea
        if has_focus:
            self._show_textarea_cursor(True)
        self._textarea_emoji_font_applied = False
        self._on_show = on_show
        self._on_hide = on_hide

        # The newline key is only meaningful for multi-line textareas.
        if textarea is not None and textarea.get_one_line():
            self.mode_info = self._single_line_mode_info()
        else:
            self.mode_info = dict(type(self).mode_info)

        # NOTE: We deliberately DO NOT call self._keyboard.set_textarea()
        # to avoid LVGL's automatic character insertion.
        # Hook each textarea once: set_textarea() is also how an activity with
        # several fields retargets the keyboard, and a second CLICKED handler
        # would show the keyboard twice per tap (two animations, two timers).
        if textarea is not None and not any(t is textarea for t in self._hooked_textareas):
            textarea.add_event_cb(lambda *args: self.show_keyboard(), lv.EVENT.CLICKED, None)
            self._hooked_textareas.append(textarea)

        # Apply the selected maps by refreshing the current mode.
        self.set_mode(self._current_mode if self._current_mode is not None else self.MODE_LOWERCASE)

    def _ensure_textarea_emoji_font(self, textarea, text):
        if self._textarea_emoji_font_applied:
            return
        if not self._contains_emoji(text):
            return

        current_font = None
        try:
            current_font = textarea.get_style_text_font(lv.PART.MAIN)
        except Exception:
            pass

        family = None
        size = 12
        if current_font is not None:
            # A fallback can be a language supplement, exposed as an
            # opaque LVGL pointer. Preserve the active font's line height.
            height = current_font.get_line_height()
            size = max(1, int(height))
            for record in FontManager._get_builtin_font_records():
                if record["font"] is current_font or record.get("localized") is current_font:
                    family = record["family"]
                    size = record["size"]
                    break
                # A style lookup can also return a new wrapper.
                if record["family"] == "Montserrat" and record["font"].get_line_height() == height:
                    size = record["size"]

        emoji_font = FontManager.getFont(size=size, family=family, emoji=True)
        textarea.set_style_text_font(emoji_font, lv.PART.MAIN)
        self._textarea_emoji_font_applied = True

    def _contains_emoji(self, text):
        if not text:
            return False

        for char in text:
            if FontManager.isEmojiCodepoint(ord(char)):
                return True
        return False

    def get_textarea(self):
        """
        Get the textarea that this keyboard types into.

        Returns:
            The lv.textarea widget, or None if not connected
        """
        return self._textarea

    def set_mode(self, mode):
        self._current_mode = mode
        key_map, ctrl_map = self.mode_info[mode]
        self._keyboard.set_map(mode, key_map, ctrl_map)
        self._keyboard.set_mode(mode)

    def scroll_after_show(self, timer):
        #self._textarea.scroll_to_view_recursive(True) # makes sense but doesn't work and breaks the keyboard scroll
        self._keyboard.scroll_to_view_recursive(True)

    def focus_on_keyboard(self, timer=None):
        default_group = lv.group_get_default()
        if default_group:
            lv.group_focus_obj(self._keyboard)
        # lv_group_focus_obj() does not set LV_STATE_FOCUS_KEY, and the theme
        # only highlights the selected key in that state. Add it once the user
        # navigates with direction keys, so keypad users can see their
        # selection while touch-only use keeps a clean keyboard (issue #274).
        from .focus import is_focus_nav_active
        if is_focus_nav_active():
            self._keyboard.add_state(lv.STATE.FOCUS_KEY)

    def scroll_back_after_hide(self, timer):
        self._parent.scroll_to_y(self._saved_scroll_y, True)
        if self._on_hide:
            self._on_hide()

    def show_keyboard(self):
        if self._on_show:
            self._on_show()
        self._saved_scroll_y = self._parent.get_scroll_y()
        WidgetAnimator.smooth_show(self._keyboard, duration=500)
        # Scroll to view on a timer because it will be hidden initially
        lv.timer_create(self.scroll_after_show, 250, None).set_repeat_count(1)
        # When this is done from a timer, focus styling is not applied so the user doesn't see which button is selected.
        # Maybe because there's no active indev anymore?
        # Maybe it will be fixed in an update of LVGL 9.4 to a later version?
        # lv.timer_create(self.focus_on_keyboard,750,None).set_repeat_count(1)
        # Workaround: show the keyboard immediately and then focus on it - that works, and doesn't seem to flicker as feared:
        self._keyboard.remove_flag(lv.obj.FLAG.HIDDEN)
        self.focus_on_keyboard()

    def hide_keyboard(self):
        WidgetAnimator.smooth_hide(self._keyboard, duration=500)
        # Do this after the hide so the scrollbars disappear automatically if not needed
        scroll_timer = lv.timer_create(self.scroll_back_after_hide,550,None).set_repeat_count(1)

    # Python magic method for automatic method forwarding
    def __getattr__(self, name):
        """
        Forward any undefined method/attribute to the underlying LVGL keyboard.

        This allows MposKeyboard to support ALL lv.keyboard methods automatically
        without needing to manually wrap each one. Any method not defined on
        MposKeyboard will be forwarded to self._keyboard.

        Examples:
            keyboard.set_textarea(ta)       # Works
            keyboard.align(lv.ALIGN.CENTER) # Works
            keyboard.set_style_opa(128, lv.PART.MAIN)  # Works
            keyboard.any_lvgl_method()      # Works!
        """
        # Forward to the underlying keyboard object
        return getattr(self._keyboard, name)
