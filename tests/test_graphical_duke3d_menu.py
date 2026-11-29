"""A launch lands on the title menu, and the menu starts the game.

The activity used to be built to drop the player into E1L1 (the core cannot sit
in the engine's blocking menu loop), which skipped the menu the game opens on.
Duke now starts on the menu and enters a level when the player picks one; the
menu loop itself is driven from the per-frame tick.
"""

import sys
import time
import unittest

import lvgl as lv  # noqa: F401  (graphical test: the runner boots LVGL)

APP_DIR = "apps/com.micropythonos.duke3d"
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

try:
    import duke3d  # noqa: E402
    import duke_controls  # noqa: E402
except ImportError:  # the app is not installed on this checkout/device
    duke3d = None
    duke_controls = None


class _Surface:
    """The smallest surface the engine adapter accepts (see the death test)."""

    _active = True

    def __init__(self, width, height):
        self.width = width
        self.height = height
        self.rows_per_band = 45
        self.buffer = bytearray(width * height * 2)

    def invalidate_band(self, band):
        pass

    def flush(self):
        pass


class TestDuke3DMenu(unittest.TestCase):

    def setUp(self):
        if duke3d is None:
            self.skipTest("the Duke3D app is not installed")
        if sys.platform == "darwin":
            self.skipTest("the desktop engine needs a low mapping macOS lacks")
        if sys.platform == "esp32":
            self.skipTest("the engine runs as a core on a badge, not a module")
        try:
            self.engine = duke3d._NatmodEngine()
        except Exception as error:
            self.skipTest("no native engine module: %s" % (error,))
        self.surface = _Surface(duke3d.GAME_WIDTH, duke3d.GAME_HEIGHT)
        self.now = time.ticks_ms()

    def tearDown(self):
        # The module outlives a session: a second start() in the same process
        # needs the first one stopped (sound, GRP index, timer).
        try:
            self.engine.stop()
        except Exception:
            pass

    def _tick(self, count=1):
        for _ in range(count):
            self.now += 33
            self.engine.tick(self.now)

    def _press(self, code, count=4):
        self.engine.key(code, True)
        self._tick(count)
        self.engine.key(code, False)
        self._tick(count)

    def _start(self):
        grp, size = duke3d.prepare_grp(lambda *args: None)
        self.now = time.ticks_ms()
        self.engine.start((grp, size), self.surface, self.now)

    def test_a_launch_lands_on_the_menu_not_in_a_level(self):
        self._start()
        self._tick(10)
        mode = self.engine._duke.debug_mode()
        self.assertEqual(mode[0] & 1, 1, "the main menu is not up")
        self.assertEqual(mode[0] & 4, 0, "a launch entered the game")
        # The menu picture is drawn: the frame is not the empty surface.
        self.assertTrue(any(self.surface.buffer), "the menu drew nothing")

    def test_new_game_from_the_menu_starts_the_level(self):
        self._start()
        self._tick(10)
        # Main menu -> NEW GAME, SELECT EPISODE -> E1, SELECT SKILL -> accept
        # the highlighted one. Each menu takes its Enter on the next frame.
        for _ in range(3):
            self._press(duke_controls.KEY_ENTER, 6)
            self._tick(6)
        mode = self.engine._duke.debug_mode()
        self.assertEqual(mode[0] & 4, 4,
                         "the menu did not start the game (mode %d)" % (mode[0],))
        self.assertTrue(mode[3] >= 0,
                        "no sector is loaded (sector %d)" % (mode[3],))
        self._tick(40)
        self.assertEqual(self.engine._duke.debug_mode()[0] & 4, 4,
                         "the game left the level after a few frames")


if __name__ == "__main__":
    unittest.main()
