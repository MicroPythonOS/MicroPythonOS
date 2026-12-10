import ast
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]


def load_function(path, name, modules):
    tree = ast.parse((ROOT / path).read_text())
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == name
    )
    namespace = {"logger": Mock()}
    with patch.dict(sys.modules, modules):
        exec(compile(ast.Module(body=[function], type_ignores=[]), path, "exec"), namespace)
        return namespace[name]


class DetectionTests(unittest.TestCase):
    def detect(self, scans):
        """scans: list of address lists returned by successive bus scans."""
        events = []

        class Pin:
            IN = 0
            OUT = 1
            PULL_UP = 2

            def __init__(self, number, mode=None, pull=None, value=None):
                self.number = number
                events.append(("pin", number, mode, value))

            def init(self, mode, pull=None):
                events.append(("init", self.number, mode))

        remaining = list(scans)

        class Bus:
            def __init__(self, scl, sda, **kwargs):
                self.pins = (scl.number, sda.number)

            def scan(self):
                events.append(("scan", self.pins))
                return remaining.pop(0) if remaining else []

        machine = types.SimpleNamespace(Pin=Pin, SoftI2C=Bus)
        fake_time = types.SimpleNamespace(sleep_ms=lambda ms: None)
        modules = {"machine": machine, "time": fake_time}
        detect = load_function("internal_filesystem/lib/mpos/main.py", "detect_lilygo_t_deck", modules)
        with patch.dict(sys.modules, modules):
            return detect(), events

    def test_t_deck_detected(self):
        found, events = self.detect([[0x14, 0x55]])
        self.assertTrue(found)
        self.assertIn(("pin", 10, 1, 1), events)
        self.assertNotIn(("init", 10, 0), events)  # peripherals stay powered

    def test_other_touch_address(self):
        found, _ = self.detect([[0x5D, 0x55]])
        self.assertTrue(found)

    def test_waits_for_slow_keyboard(self):
        found, events = self.detect([[0x5D], [0x5D], [0x5D, 0x55]])
        self.assertTrue(found)
        self.assertEqual(sum(1 for e in events if e[0] == "scan"), 3)

    def test_gt911_board_without_keyboard_is_not_t_deck(self):
        found, events = self.detect([[0x5D]] * 10)
        self.assertFalse(found)
        self.assertEqual(sum(1 for e in events if e[0] == "scan"), 5)

    def test_no_touch_gives_up_after_one_scan_and_releases_pins(self):
        found, events = self.detect([[0x55]])
        self.assertFalse(found)
        self.assertEqual(sum(1 for e in events if e[0] == "scan"), 1)
        self.assertIn(("init", 10, 0), events)
        released = {e[1] for e in events if e[0] == "pin" and e[2] == 0 and e[1] in (8, 18)}
        self.assertEqual(released, {8, 18})


class FakeKeypadDriver:
    PRESSED = 1
    RELEASED = 0

    def __init__(self):
        self._last_key = ord(" ")


def load_keyboard_module():
    key = types.SimpleNamespace(
        UP=17, DOWN=18, LEFT=20, RIGHT=19, ENTER=10, ESC=27, BACKSPACE=8, NEXT=9, PREV=11
    )
    lvgl = types.ModuleType("lvgl")
    lvgl.KEY = key
    keypad_framework = types.ModuleType("keypad_framework")
    keypad_framework.KeypadDriver = FakeKeypadDriver
    ui = types.ModuleType("mpos.ui")
    ui.back_screen = Mock()
    focus = types.ModuleType("mpos.ui.focus_direction")
    focus.move_focus_direction = Mock()
    ui.focus_direction = focus
    mpos = types.ModuleType("mpos")
    mpos.ui = ui
    clock = [0]
    fake_time = types.SimpleNamespace(
        ticks_ms=lambda: clock[0], ticks_diff=lambda a, b: a - b
    )
    modules = {
        "lvgl": lvgl,
        "keypad_framework": keypad_framework,
        "mpos": mpos,
        "mpos.ui": ui,
        "mpos.ui.focus_direction": focus,
        "time": fake_time,
    }
    path = ROOT / "internal_filesystem/lib/drivers/indev/lilygo_t_deck_keyboard.py"
    module = types.ModuleType("lilygo_t_deck_keyboard")
    with patch.dict(sys.modules, modules):
        exec(compile(path.read_text(), str(path), "exec"), module.__dict__)
    module.time = fake_time
    return module, key, clock, ui, focus


class FakeBus:
    def __init__(self):
        self.keys = []
        self.writes = []

    def readfrom_into(self, address, buf):
        buf[0] = self.keys.pop(0) if self.keys else 0

    def writeto(self, address, data):
        self.writes.append((address, bytes(data)))


class FakePin:
    IRQ_FALLING = 1
    IRQ_RISING = 2

    def __init__(self, value=1):
        self._value = value
        self.handler = None

    def irq(self, handler, trigger):
        self.handler = handler

    def value(self):
        return self._value


class KeyboardTests(unittest.TestCase):
    def setUp(self):
        self.module, self.key, self.clock, self.ui, self.focus = load_keyboard_module()
        self.bus = FakeBus()
        self.balls = [FakePin() for _ in range(4)]
        self.click = FakePin()
        self.keyboard = self.module.TDeckKeyboard(
            self.bus, trackball_pins=self.balls, click_pin=self.click,
            trackball_pulses_per_step=2,
        )

    def drain(self, max_reads=50):
        events = []
        for _ in range(max_reads):
            self.clock[0] += 25
            event = self.keyboard._get_key()
            if event is None:
                break
            events.append(event)
        return events

    def test_ascii_key_is_a_press_release_pair(self):
        self.bus.keys = [ord("a")]
        self.assertEqual(self.drain(), [(1, ord("a")), (0, ord("a"))])

    def test_special_keys(self):
        self.bus.keys = [0x0D, 0x08]
        events = self.drain()
        self.assertEqual([e[1] for e in events if e[0] == 1], [self.key.ENTER, self.key.BACKSPACE])

    def test_non_printable_codes_are_ignored(self):
        self.bus.keys = [0x01, 0xFF]
        self.assertEqual(self.drain(), [])

    def test_trackball_pulses_become_steps(self):
        for _ in range(5):
            self.balls[self.module.TRACKBALL_DOWN].handler(None)
        events = self.drain()
        self.assertEqual([e for e in events if e[0] == 1], [(1, self.key.DOWN)] * 2)
        self.assertEqual(self.focus.move_focus_direction.call_count, 2)
        self.focus.move_focus_direction.assert_called_with(180)

    def test_short_click_is_enter(self):
        self.click._value = 0
        self.drain()
        self.assertEqual(self.keyboard.held_keys(), (self.key.ENTER,))
        self.click._value = 1
        self.assertEqual(self.drain(), [(1, self.key.ENTER), (0, self.key.ENTER)])
        self.assertEqual(self.keyboard.held_keys(), ())

    def test_long_click_is_back(self):
        self.click._value = 0
        self.keyboard._get_key()
        self.clock[0] += 700
        events = self.drain()
        self.assertIn((1, self.key.ESC), events)
        self.ui.back_screen.assert_called_once()
        self.click._value = 1
        self.assertEqual(self.drain(), [])  # no ENTER after a long press

    def test_i2c_error_is_not_fatal(self):
        def broken(address, buf):
            raise OSError(19)
        self.bus.readfrom_into = broken
        self.assertEqual(self.drain(), [])

    def test_keyboard_backlight(self):
        self.keyboard.set_keyboard_backlight(300)
        self.assertEqual(self.bus.writes, [(0x55, b"\x01\xff")])


class BoardFileTests(unittest.TestCase):
    def test_board_file_parses(self):
        ast.parse((ROOT / "internal_filesystem/lib/mpos/board/lilygo_t_deck.py").read_text())

    def test_detection_runs_before_t_watch_and_t_display_probes(self):
        source = (ROOT / "internal_filesystem/lib/mpos/main.py").read_text()
        t_deck = source.index('return "lilygo_t_deck"')
        self.assertLess(t_deck, source.index('return "lilygo_t_watch_s3_plus"'))
        self.assertLess(t_deck, source.index('return "lilygo_t_display_s3"'))


if __name__ == "__main__":
    unittest.main()
