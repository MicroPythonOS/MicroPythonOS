"""The host-side pieces both native games need: a RAM asset, and a home for files.

Doom and Duke each inflate a deflated data file into a buffer that the engine
reads, never to storage, and each gives the engine a private directory under
``prefs/``. Both used to carry their own copy of that code; these tests pin the
shared version down.
"""

import os
import sys
import unittest

from mpos.ui import native_assets


class _Buffer:
    def __init__(self, name):
        self.name = name


class TestAssetBuffers(unittest.TestCase):

    def test_a_host_without_mpos_core_gets_a_bytearray(self):
        # The desktop: no C heap to protect, and the collector owns the memory.
        buffer = native_assets.asset_buffer(64)
        self.assertEqual(len(buffer), 64)
        self.assertIsInstance(buffer, bytearray)

    def test_freeing_a_buffer_the_host_does_not_own_is_harmless(self):
        # A bytearray, a C allocation on a host that has no mpos_core, and a
        # list of chunks all have to survive a release.
        native_assets.free_asset_buffer(None)
        native_assets.free_asset_buffer(bytearray(16))
        native_assets.free_asset_buffer([bytearray(16), bytearray(16)])

    def test_freeing_with_mpos_core_releases_every_chunk(self):
        freed = []

        class _Core:
            @staticmethod
            def buffer_free(part):
                freed.append(part)

        first, second = _Buffer("first"), _Buffer("second")
        saved = sys.modules.get("mpos_core")
        try:
            sys.modules["mpos_core"] = _Core
            native_assets.free_asset_buffer([first, second])
            native_assets.free_asset_buffer(first)
        finally:
            if saved is None:
                sys.modules.pop("mpos_core", None)
            else:
                sys.modules["mpos_core"] = saved
        self.assertEqual(freed, [first, second, first])


class TestPaths(unittest.TestCase):

    def tearDown(self):
        try:
            os.rmdir("prefs/com.example.assetstest")
        except OSError:
            pass

    def test_an_absolute_path_is_left_alone(self):
        self.assertEqual(native_assets.absolute("/sdcard/doom1.wad"),
                         "/sdcard/doom1.wad")

    def test_a_relative_path_is_resolved_against_the_current_directory(self):
        cwd = os.getcwd()
        resolved = native_assets.absolute("prefs/x")
        self.assertTrue(resolved.startswith("/"), resolved)
        self.assertTrue(resolved.endswith("/prefs/x"), resolved)
        self.assertTrue(resolved.startswith(cwd), "not under the cwd")

    def test_the_prefs_directory_is_created_under_the_app_name(self):
        path = native_assets.prefs_directory("com.example.assetstest")
        os.stat(path)
        self.assertTrue(path.startswith("/"), path)
        self.assertTrue(path.endswith("/prefs/com.example.assetstest"), path)
        # Calling it again is fine: the engine asks for it on every launch.
        self.assertEqual(
            native_assets.prefs_directory("com.example.assetstest"), path)

    def test_nested_directories_are_created(self):
        base = native_assets.prefs_directory("com.example.assetstest")
        native_assets.make_dirs(base + "/duke3d/saves")
        os.stat(base + "/duke3d/saves")
        try:
            os.rmdir(base + "/duke3d/saves")
            os.rmdir(base + "/duke3d")
        except OSError:
            pass


if __name__ == "__main__":
    unittest.main()
