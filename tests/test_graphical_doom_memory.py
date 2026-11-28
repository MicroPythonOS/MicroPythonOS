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

    def test_a_collection_does_not_take_the_engines_memory(self):
        if natmod is None:
            self.skipTest("no native module for this host")
        wad = _find_wad()
        if wad is None:
            self.skipTest("no WAD installed")

        natmod.create(wad, doom.ZONE_MB, "prefs/com.micropythonos.doom")
        try:
            roots = getattr(natmod, "_roots", None)
            self.assertTrue(roots, "the module does not keep its memory rooted")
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
            natmod.clear_wad()


if __name__ == "__main__":
    unittest.main()
