"""The native Doom engine's memory survives a garbage collection.

The desktop engine is a MicroPython native module, so everything Doom allocates
(the zone, the framebuffer, the WAD file) hangs off C globals that the collector
does not scan. The module keeps a by-ref view of them in a list in its globals;
without that, one collection frees the zone under the running engine and the
title screen draws a garbage patch a few seconds later ("Bad V_DrawPatch"),
followed by a crash.

The engine is booted for real here, which leaves it on its title screen: keep
this in its own file so the app tests in test_graphical_doom.py get a fresh
process and a fresh engine.
"""

import gc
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


def _find_wad():
    for path in WAD_PATHS:
        try:
            open(path, "rb").close()
            return path
        except Exception:
            continue
    return None


class TestTheEnginesMemory(unittest.TestCase):

    CONFIG = "prefs/com.micropythonos.doom"

    def setUp(self):
        if natmod is None:
            self.skipTest("no native module for this host")
        wad = _find_wad()
        if wad is None:
            self.skipTest("no WAD installed")
        self.wad = wad

    def test_a_collection_does_not_take_the_engines_memory(self):
        zone = bytearray(doom.ZONE_BYTES)
        natmod.create(self.wad, doom.ZONE_MB, self.CONFIG, zone)
        try:
            for step in range(40):
                natmod.tick(step * 24)

            gc.collect()

            # Hand whatever the collection freed to somebody else, the way the
            # OS allocator would: the engine has to keep drawing from its own
            # memory, not from a block that now belongs to a bytearray.
            litter = [bytearray(2048) for _ in range(64)]
            self.assertEqual(len(litter), 64)
            for step in range(40):
                natmod.tick(1000 + step * 24)

            frame = natmod.frame()
            self.assertTrue(any(frame), "the engine stopped drawing")
        finally:
            natmod.destroy()

    def test_the_zip_wad_boots_with_an_external_zone(self):
        # The zip path hands the module a memory buffer instead of a file, and
        # still takes the host's zone: the two allocations must not be confused.
        real_find_wad = doom.find_wad
        doom.find_wad = lambda intent=None: None
        try:
            wad = doom.prepare_wad(None, lambda *args: None)
        finally:
            doom.find_wad = real_find_wad
        if wad is None or wad.buffer is None:
            self.skipTest("the WAD zip cannot be inflated on this host")

        zone = bytearray(doom.ZONE_BYTES)
        natmod.create_from_memory(
            wad.buffer, doom.ZONE_MB, self.CONFIG, zone)
        try:
            for step in range(40):
                natmod.tick(step * 24)
            self.assertTrue(any(natmod.frame()),
                            "the in-memory WAD did not boot")
        finally:
            natmod.destroy()

    def test_a_stopped_engine_boots_again_cleanly(self):
        # destroy() is what lets the app hand the zone back: the next create()
        # must run the whole engine boot again, not the old title-screen
        # shortcut on top of dead globals.
        zone = bytearray(doom.ZONE_BYTES)
        natmod.create(self.wad, doom.ZONE_MB, self.CONFIG, zone)
        try:
            for step in range(40):
                natmod.tick(step * 24)
            first = bytes(natmod.frame())
            self.assertTrue(any(first), "the first boot drew nothing")
        finally:
            natmod.destroy()

        # A stopped engine has no frame left to read.
        self.assertIsNone(natmod.frame())

        zone = bytearray(doom.ZONE_BYTES)
        natmod.create(self.wad, doom.ZONE_MB, self.CONFIG, zone)
        try:
            for step in range(1000, 1040):
                natmod.tick(step * 24)
            second = bytes(natmod.frame())
            self.assertTrue(any(second), "the second boot drew nothing")
        finally:
            natmod.destroy()

    def test_destroy_without_a_session_is_harmless(self):
        natmod.destroy()
        self.assertIsNone(natmod.frame())


if __name__ == "__main__":
    unittest.main()
