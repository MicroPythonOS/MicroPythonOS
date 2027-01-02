import lvgl as lv
import keypad_framework
import time

import mpos.ui
import mpos.ui.focus_direction


KEYBOARD_ADDRESS = 0x55
KEYBOARD_BACKLIGHT_COMMAND = 0x01

TRACKBALL_UP = 0
TRACKBALL_DOWN = 1
TRACKBALL_LEFT = 2
TRACKBALL_RIGHT = 3

_TRACKBALL_KEYS = (lv.KEY.UP, lv.KEY.DOWN, lv.KEY.LEFT, lv.KEY.RIGHT)

_KEYBOARD_SPECIAL = {
    0x08: getattr(lv.KEY, "BACKSPACE", 8),
    0x0A: lv.KEY.ENTER,
    0x0D: lv.KEY.ENTER,
    0x1B: lv.KEY.ESC,
    0x7F: getattr(lv.KEY, "BACKSPACE", 8),
}


class TDeckKeyboard(keypad_framework.KeypadDriver):
    """LVGL keypad indev for the LilyGO T-Deck keyboard and trackball.

    The keyboard is an ESP32-C3 on I2C that answers a one-byte read with the
    ASCII code of the last key pressed, or 0 when there is none. It reports
    presses only, so each key becomes a press/release pair.

    The trackball has one hall-sensor output per direction that toggles as
    the ball rolls; edges are counted in GPIO interrupts and every
    `trackball_pulses_per_step` edges become one arrow key. Its click is a
    plain button (GPIO 0): a short press is ENTER, a long press is ESC.
    """

    def __init__(
        self,
        i2c_bus,
        address=KEYBOARD_ADDRESS,
        trackball_pins=None,
        click_pin=None,
        trackball_pulses_per_step=2,
        long_press_ms=600,
        keyboard_poll_ms=20,
    ):
        super().__init__()
        self._bus = i2c_bus
        self._address = address
        self._read_buf = bytearray(1)
        self._queue = []
        self._pulses = [0, 0, 0, 0]
        self._pulses_per_step = max(1, trackball_pulses_per_step)
        self._click_pin = click_pin
        self._click_down_ms = None
        self._click_long_sent = False
        self._long_press_ms = long_press_ms
        self._keyboard_poll_ms = keyboard_poll_ms
        self._last_keyboard_poll_ms = None
        self._repeat_enabled = True
        self._keyboard_errors = 0
        self._trackball_pins = trackball_pins or ()
        for direction, pin in enumerate(self._trackball_pins):
            if pin is not None:
                pin.irq(
                    handler=lambda _pin, d=direction: self._trackball_edge(d),
                    trigger=pin.IRQ_FALLING | pin.IRQ_RISING,
                )

    def _trackball_edge(self, direction):
        self._pulses[direction] += 1

    def held_keys(self):
        """ENTER while the trackball is pressed; key presses have no hold."""
        if self._click_down_ms is not None and not self._click_long_sent:
            return (lv.KEY.ENTER,)
        return ()

    def set_repeat_enabled(self, enabled):
        self._repeat_enabled = bool(enabled)

    def set_keyboard_backlight(self, level):
        """Keyboard backlight brightness, 0 (off) to 255."""
        level = max(0, min(255, int(level)))
        self._bus.writeto(self._address, bytes((KEYBOARD_BACKLIGHT_COMMAND, level)))

    def _fire_mpos_nav_hook(self, state, key):
        if state != self.PRESSED:
            return
        if key == lv.KEY.ESC:
            mpos.ui.back_screen()
        elif key == lv.KEY.RIGHT:
            mpos.ui.focus_direction.move_focus_direction(90)
        elif key == lv.KEY.LEFT:
            mpos.ui.focus_direction.move_focus_direction(270)
        elif key == lv.KEY.UP:
            mpos.ui.focus_direction.move_focus_direction(0)
        elif key == lv.KEY.DOWN:
            mpos.ui.focus_direction.move_focus_direction(180)

    @staticmethod
    def ascii_to_lv(code):
        if code in _KEYBOARD_SPECIAL:
            return _KEYBOARD_SPECIAL[code]
        if 0x20 <= code < 0x7F:
            return code
        return None

    def _tap(self, key):
        self._queue.append((self.PRESSED, key))
        self._queue.append((self.RELEASED, key))

    def _poll_keyboard(self, now):
        if self._last_keyboard_poll_ms is not None and time.ticks_diff(now, self._last_keyboard_poll_ms) < self._keyboard_poll_ms:
            return
        self._last_keyboard_poll_ms = now
        try:
            self._bus.readfrom_into(self._address, self._read_buf)
        except OSError:
            self._keyboard_errors += 1
            return
        key = self.ascii_to_lv(self._read_buf[0])
        if key is not None:
            self._tap(key)

    def _poll_trackball(self):
        for direction in range(4):
            count = self._pulses[direction]
            steps = count // self._pulses_per_step
            if steps:
                self._pulses[direction] = count - steps * self._pulses_per_step
                for _ in range(steps):
                    self._tap(_TRACKBALL_KEYS[direction])

    def _poll_click(self, now):
        if self._click_pin is None:
            return
        pressed = self._click_pin.value() == 0
        if pressed and self._click_down_ms is None:
            self._click_down_ms = now
            self._click_long_sent = False
        elif pressed and not self._click_long_sent:
            if time.ticks_diff(now, self._click_down_ms) >= self._long_press_ms:
                self._click_long_sent = True
                self._tap(lv.KEY.ESC)
        elif not pressed and self._click_down_ms is not None:
            if not self._click_long_sent:
                self._tap(lv.KEY.ENTER)
            self._click_down_ms = None
            self._click_long_sent = False

    def _get_key(self):
        if not self._queue:
            now = time.ticks_ms()
            self._poll_click(now)
            self._poll_trackball()
            self._poll_keyboard(now)
        if self._queue:
            state, key = self._queue.pop(0)
            self._fire_mpos_nav_hook(state, key)
            return state, key
        return None

    def _read(self, drv, data):  # NOQA
        key = self._get_key()
        if key is None:
            state = self.RELEASED
            key = self._last_key
        else:
            state, key = key
        data.key = self._last_key = key
        data.state = self._current_state = state
        data.continue_reading = bool(self._queue)
