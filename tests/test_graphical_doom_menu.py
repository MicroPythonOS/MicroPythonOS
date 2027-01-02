"""The real engine's menu reacts to a finger, not just to key events.

The app's touch routing is covered against a fake engine in
``test_graphical_doom.py``. This file boots the desktop native module for real
and drives the C side through the same three calls the app makes, so a row tap
and a drag are checked against Doom's own ``itemOn`` and save slots instead of
against a recording double.

Booting the engine needs a WAD, so these tests skip when none is installed.
They also use their own config directory: a save left behind by a play session
would change which slots are occupied.
"""

import os
import sys
import unittest

APP_DIR = "apps/com.micropythonos.doom"
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import doom  # noqa: E402

try:
    import module_x64 as natmod
except Exception:  # noqa: BLE001 - no native module for this host
    natmod = None

WAD_PATHS = ("doom1.wad", "/doom1.wad", "/sdcard/doom1.wad")

# Doom's menu geometry (m_menu.c): the text row starts here and rows are 16 px
# apart; the hit test starts five pixels above the first text row, at the skull.
MAIN_X, MAIN_Y = 97, 64
OPTIONS_X, OPTIONS_Y = 60, 37
LOAD_X, LOAD_Y = 80, 54


def _find_wad():
    for path in WAD_PATHS:
        try:
            open(path, "rb").close()
            return path
        except Exception:
            continue
    return None


class TestTheRealEnginesMenu(unittest.TestCase):

    CONFIG = "prefs/doom_menu_test"

    def setUp(self):
        if natmod is None:
            self.skipTest("no native module for this host")
        wad = _find_wad()
        if wad is None:
            self.skipTest("no WAD installed")
        if not self._exists(self.CONFIG + "/.savegame"):
            try:
                os.mkdir(self.CONFIG + "/.savegame")
            except OSError:
                pass
        self._clear_saves()
        self.now = 0
        self.zone = bytearray(doom.ZONE_BYTES)
        natmod.create(wad, doom.ZONE_MB, self.CONFIG, self.zone)
        self._tick(20)
        self.assertFalse(natmod.menu_active())

    def tearDown(self):
        natmod.destroy()
        self._clear_saves()

    # -- helpers -----------------------------------------------------------

    def _exists(self, path):
        try:
            os.stat(path)
            return True
        except OSError:
            return False

    def _clear_saves(self):
        for slot in range(6):
            try:
                os.remove("%s/.savegame/doomsav%d.dsg" % (self.CONFIG, slot))
            except OSError:
                pass

    def _tick(self, count=4):
        for _ in range(count):
            self.now += 24
            natmod.tick(self.now)

    def _key(self, code):
        natmod.key(code, True)
        natmod.key(code, False)
        self._tick()

    def _row_y(self, y, row):
        return y + row * 16 + 8

    def _tap(self, x, y):
        self.assertTrue(natmod.menu_tap(x, y))
        self._tick()

    def _open_menu(self):
        self._key(doom.KEY_ESCAPE)
        self.assertTrue(natmod.menu_active(), "the menu did not open")

    # -- the API -----------------------------------------------------------

    def test_without_a_menu_a_tap_is_not_the_menus(self):
        self.assertEqual(natmod.menu_active(), False)
        self.assertEqual(natmod.menu_item(), -1)
        self.assertFalse(natmod.menu_tap(MAIN_X + 8, MAIN_Y + 8))
        self.assertFalse(natmod.menu_scroll(1))

    def test_the_main_menu_scrolls_by_rows_and_clamps(self):
        self._open_menu()
        self.assertEqual(natmod.menu_item(), 0)
        natmod.menu_scroll(1)
        self.assertEqual(natmod.menu_item(), 1)
        natmod.menu_scroll(2)
        self.assertEqual(natmod.menu_item(), 3)
        natmod.menu_scroll(-1)
        self.assertEqual(natmod.menu_item(), 2)
        natmod.menu_scroll(-10)
        self.assertEqual(natmod.menu_item(), 0, "a drag wrapped past the top")
        natmod.menu_scroll(10)
        self.assertEqual(natmod.menu_item(), 5, "a drag wrapped past the end")

    def test_a_tap_on_the_options_row_opens_it(self):
        self._open_menu()
        self._tap(MAIN_X + 8, self._row_y(MAIN_Y, 1))
        # Options starts on its first item, so the tap took the row and not
        # just the cursor.
        self.assertEqual(natmod.menu_item(), 0)
        # Three real rows, then an empty one (status -1), which a drag skips.
        natmod.menu_scroll(1)
        self.assertEqual(natmod.menu_item(), 1)
        natmod.menu_scroll(1)
        self.assertEqual(natmod.menu_item(), 2)
        natmod.menu_scroll(1)
        self.assertEqual(natmod.menu_item(), 3)
        natmod.menu_scroll(1)
        self.assertEqual(natmod.menu_item(), 5, "scrolled onto an empty row")
        natmod.menu_scroll(1)
        self.assertEqual(natmod.menu_item(), 7, "scrolled onto an empty row")
        natmod.menu_scroll(1)
        self.assertEqual(natmod.menu_item(), 7, "scrolled past the last row")

    def test_a_tap_outside_the_rows_is_consumed_but_changes_nothing(self):
        self._open_menu()
        natmod.menu_scroll(2)
        self.assertEqual(natmod.menu_item(), 2)
        self._tap(5, 5)
        self.assertEqual(natmod.menu_item(), 2)

    def test_an_empty_load_slot_moves_the_cursor_and_does_not_load(self):
        # Load Game has six rows; with no saves every row has status 0, so a
        # tap moves the skull but must not start a load. This is the behaviour
        # recorded for the follow-up: the list is not empty-looking, and the
        # cursor on slot 1 does not auto-load anything.
        self._open_menu()
        self._tap(MAIN_X + 8, self._row_y(MAIN_Y, 2))
        self.assertEqual(natmod.menu_item(), 0)
        self._tap(LOAD_X + 8, self._row_y(LOAD_Y, 3))
        self.assertEqual(natmod.menu_item(), 3)
        self.assertTrue(natmod.menu_active(), "an empty slot started a load")
        natmod.menu_scroll(10)
        self.assertEqual(natmod.menu_item(), 5)
        natmod.menu_scroll(-10)
        self.assertEqual(natmod.menu_item(), 0)
        self._tap(LOAD_X + 8, self._row_y(LOAD_Y, 0))
        self.assertEqual(natmod.menu_item(), 0)
        self.assertTrue(natmod.menu_active())

    def test_load_game_waits_for_a_deliberate_slot_choice(self):
        # Two occupied slots with different descriptions: opening the list
        # must not activate slot 0 by itself, and one tap must load exactly
        # the slot it lands on. This is the regression for the reported
        # first-slot auto-load and the one-off empty natmod list.
        self._start_a_game()
        self._open_menu()
        self._tap(MAIN_X + 8, self._row_y(MAIN_Y, 3))       # Save Game
        self._tap(LOAD_X + 8, self._row_y(LOAD_Y, 0))       # slot 0
        self._key(doom.KEY_ENTER)                           # write it
        self.assertFalse(natmod.menu_active())
        source = "%s/.savegame/doomsav0.dsg" % (self.CONFIG)
        with open(source, "rb") as handle:
            saved = bytearray(handle.read())
        description = b"BETA"
        saved[0:24] = description + b"\x00" * (24 - len(description))
        with open("%s/.savegame/doomsav1.dsg" % (self.CONFIG), "wb") as handle:
            handle.write(saved)

        self._open_menu()
        self._tap(MAIN_X + 8, self._row_y(MAIN_Y, 2))       # Load Game
        self.assertTrue(natmod.menu_active())
        self.assertEqual(natmod.menu_item(), 0)
        self._tick(100)
        self.assertTrue(natmod.menu_active(), "the first slot auto-loaded")
        self.assertEqual(natmod.menu_item(), 0)

        # Slot 1 is occupied: one tap loads it and closes the menu.
        self._tap(LOAD_X + 8, self._row_y(LOAD_Y, 1))
        self._tick(4)
        self.assertFalse(natmod.menu_active())

    def test_a_save_slot_takes_the_row_and_the_name_prompt_keeps_it(self):
        self._start_a_game()
        self._open_menu()
        self._tap(MAIN_X + 8, self._row_y(MAIN_Y, 3))
        self._tap(LOAD_X + 8, self._row_y(LOAD_Y, 0))
        # Save Game asked for a name; the touch that selected the row was the
        # last one allowed to move the cursor.
        self.assertEqual(natmod.menu_item(), 0)
        self._tap(LOAD_X + 8, self._row_y(LOAD_Y, 2))
        self.assertEqual(natmod.menu_item(), 0, "the name prompt moved slot")
        self.assertTrue(natmod.menu_active())
        natmod.menu_scroll(1)
        self.assertEqual(natmod.menu_item(), 0)
        # Enter finishes the prompt, writes the file and closes the menu.
        self._key(doom.KEY_ENTER)
        self.assertFalse(natmod.menu_active())
        self.assertTrue(self._exists(
            "%s/.savegame/doomsav0.dsg" % (self.CONFIG)), "no save file")

        # The slot is occupied now: tapping it loads the game and closes the
        # menu, which is the difference from the empty-slot case above.
        self._open_menu()
        self._tap(MAIN_X + 8, self._row_y(MAIN_Y, 2))
        self._tap(LOAD_X + 8, self._row_y(LOAD_Y, 0))
        self._tick(4)
        self.assertFalse(natmod.menu_active())

    def _start_a_game(self):
        self._open_menu()
        self._tap(MAIN_X + 8, self._row_y(MAIN_Y, 0))       # New Game
        self._tap(48 + 8, self._row_y(63, 0))               # Episode 1
        self._tap(48 + 8, self._row_y(63, 2))               # Hurt me plenty
        self._tick(10)
        self.assertFalse(natmod.menu_active(), "the game did not start")
