"""Tests for the Doom app: one activity, one engine per host.

The engine exists twice - a flash-resident core on a badge and a MicroPython
native module on a desktop - so these tests pin down the seam the app owns and
run both paths through it:

* ``_CoreEngine`` against a fake ``mpos_core``: the surface and band handshake,
  the key queue, the file callbacks and the audio sink;
* ``_NatmodEngine`` against the real module where there is one;
* ``Doom`` itself against a fake engine: the key/touch mapping, the held-key
  rules (a keypad reports presses, a pointer reports both edges), pause/resume
  and the messages for a host that cannot run Doom.

Booting the real engine needs a WAD, which is not part of the repository, so
those tests skip when none is installed. Put one at ``internal_filesystem/doom1.wad``
(or /doom1.wad on the device) to run them.
"""

import logging
import os
import sys
import time
import unittest

import lvgl as lv

import mpos.ui
import mpos.ui.view as view
from mpos import AppManager, InputManager
from mpos.ui import topmenu
from mpos.ui.view import remove_and_stop_current_activity, screen_stack

APP_DIR = "apps/com.micropythonos.doom"
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

import mpos.ui.native_activity as native_activity  # noqa: E402
from mpos.ui.native_assets import absolute  # noqa: E402
import doom  # noqa: E402

try:
    import module_x64 as natmod
except Exception:  # noqa: BLE001 - no native module for this host
    natmod = None

SURFACE_WIDTH = 200
SURFACE_HEIGHT = 320
DRAW_BUFFER_BYTES = 28800

WAD_PATHS = ("doom1.wad", "/doom1.wad", "/sdcard/doom1.wad")


def _find_wad():
    for path in WAD_PATHS:
        try:
            open(path, "rb").close()
            return path
        except Exception:
            continue
    return None


def _wait_ms(ms):
    start = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), start) < ms:
        lv.task_handler()
        time.sleep_ms(5)


class _Event:
    def __init__(self, code=None, key=None):
        self._code = code
        self._key = key

    def get_code(self):
        return self._code

    def get_key(self):
        return self._key


class _FakeDisplay:
    """Just the two calls an engine makes when it picks a surface."""

    def __init__(self, width, height):
        self._w = width
        self._h = height

    def get_horizontal_resolution(self):
        return self._w

    def get_vertical_resolution(self):
        return self._h


class _FakeSurface:
    """A display surface that records invalidations instead of drawing."""

    panel_width = 240
    panel_height = 320

    def __init__(self, screen=None, width=None, height=None, buffer=None):
        self.width = width or SURFACE_WIDTH
        self.height = height or SURFACE_HEIGHT
        # Same rule as NativeDisplay: a band is one draw buffer of rows.
        self.rows_per_band = DRAW_BUFFER_BYTES // (self.width * 2)
        self.band_count = ((self.height + self.rows_per_band - 1)
                           // self.rows_per_band)
        self.stride = self.width * 2
        self.buffer = bytearray(self.width * self.height * 2)
        self._image_x = (self.panel_width - self.width) // 2
        self._image_y = (self.panel_height - self.height) // 2
        self._active = True
        self.invalidated = []
        self.flushed = 0
        self.bands = 0
        self.frames = 0

    def begin(self):
        self._active = True

    def end(self):
        self._active = False

    def invalidate_band(self, band):
        self.invalidated.append(band)

    def invalidate_all(self):
        pass

    def flush(self):
        self.flushed += 1

    def present_all(self, render, flush=True):
        for band in range(self.band_count):
            render(band)
        self.frames += 1


class _FakeEngine:
    """Records what the activity asks of an engine."""

    name = "fake"

    def __init__(self, size=(SURFACE_WIDTH, SURFACE_HEIGHT)):
        self.size = size
        self.started = []
        self.ticks = 0
        self.keys = []
        self.resumes = 0
        self.pauses = 0
        self.stops = 0
        self.quit = False
        self.menu = False
        self.menu_taps = []
        self.menu_scrolls = []

    def surface_size(self, display):
        return self.size

    def start(self, wad, surface):
        self.started.append((wad, surface))

    def resume(self):
        self.resumes += 1

    def pause(self):
        self.pauses += 1

    def tick(self, now):
        self.ticks += 1

    def key(self, code, pressed):
        self.keys.append((code, pressed))

    def menu_active(self):
        return self.menu

    def menu_tap(self, x, y):
        self.menu_taps.append((x, y))
        return True

    def menu_scroll(self, steps):
        self.menu_scrolls.append(steps)
        return True

    def stop(self):
        self.stops += 1


class _FakeExtent:
    """The two calls the app makes on the way to a mapped core."""

    XIP_ALIGN_BLOCKS = 16

    def available(self):
        return True

    def ensure(self, path, align=1, defrag_first=True, progress=None):
        return (0x1000, 0x2000, 0xDEADBEEF)


def _fake_wad(name="doom1.wad"):
    return doom._WadSource(name, 1805391, path=name)


class _FakeCore:
    """Records what the core engine asks of mpos_core."""

    def __init__(self):
        self.started = None
        self.ticks = 0
        self.stops = 0
        self.quit = False

    def start(self, *args):
        self.started = args

    def tick(self, now):
        self.ticks += 1

    def stop(self):
        self.stops += 1

    def mapped(self):
        return 0x43000000

    def mapped_size(self):
        return 0x20000

    def abi_version(self):
        return 6

    def audio_mix(self, buffer):
        for index in range(len(buffer)):
            buffer[index] = 1

    def quit_requested(self):
        return self.quit



class TestTheEngineSpeaksDoomsProtocol(unittest.TestCase):

    def test_the_native_module_exposes_the_engine_api(self):
        if natmod is None:
            self.skipTest("no native module for this host")
        for name in ("create", "tick", "frame", "palette", "blit_band",
                     "key", "width", "height"):
            self.assertTrue(hasattr(natmod, name), "missing %s" % name)

    def test_the_native_module_frame_is_paletted_320x200(self):
        if natmod is None:
            self.skipTest("no native module for this host")
        self.assertEqual(natmod.width(), doom.GAME_WIDTH)
        self.assertEqual(natmod.height(), doom.GAME_HEIGHT)

    def test_both_engines_take_dooms_own_key_codes(self):
        # The app sends one set of codes; a module that renumbered them would
        # silently misbind every control.
        if natmod is None:
            self.skipTest("no native module for this host")
        for attribute, code in (
                ("KEY_LEFT", doom.KEY_LEFT), ("KEY_RIGHT", doom.KEY_RIGHT),
                ("KEY_UP", doom.KEY_UP), ("KEY_DOWN", doom.KEY_DOWN),
                ("KEY_USE", doom.KEY_USE), ("KEY_FIRE", doom.KEY_FIRE),
                ("KEY_ENTER", doom.KEY_ENTER),
                ("KEY_ESCAPE", doom.KEY_ESCAPE)):
            self.assertEqual(getattr(natmod, attribute), code, attribute)


class TestCoreEngine(unittest.TestCase):
    """The badge path, against a fake mpos_core."""

    def setUp(self):
        self.core = _FakeCore()
        self._real_core = sys.modules.get("mpos_core")
        sys.modules["mpos_core"] = self.core
        self._real = {
            "find_engine": doom.find_engine,
            "extent": doom.extent,
            "prefs_dir": doom.prefs_dir,
        }
        doom.find_engine = lambda preferred=None: (
            "/apps/com.micropythonos.doom/esp32s3.xip", "esp32s3.xip")
        doom.extent = _FakeExtent()
        doom.prefs_dir = lambda: "/prefs/com.micropythonos.doom"
        self.engine = doom._CoreEngine()
        self.surface = _FakeSurface()
        self._real_pointer_xy = InputManager.pointer_xy

    def tearDown(self):
        doom.find_engine = self._real["find_engine"]
        doom.extent = self._real["extent"]
        doom.prefs_dir = self._real["prefs_dir"]
        if self._real_core is not None:
            sys.modules["mpos_core"] = self._real_core
        else:
            sys.modules.pop("mpos_core", None)

    def test_start_passes_the_surface_and_the_band_height(self):
        self.engine.start(_fake_wad(), self.surface)

        self.assertIsNotNone(self.core.started, "the core was not started")
        args = self.core.started
        self.assertEqual(args[0], doom.CORE_PARTITION)
        self.assertEqual(args[9], "doom1.wad")
        self.assertEqual(args[10], SURFACE_WIDTH)
        self.assertEqual(args[11], SURFACE_HEIGHT)
        # The core draws straight into the surface buffer, one display band at a
        # time: that is what overlaps the transfer with the next conversion.
        self.assertIs(args[12], self.surface.buffer)
        self.assertEqual(args[13], self.surface.rows_per_band)
        # The extent's CRC is checked before the blob is mapped executable, and
        # the engine writes its config next to the app, not in the cwd.
        self.assertEqual(args[14], 0xDEADBEEF)
        self.assertEqual(args[15], "/prefs/com.micropythonos.doom")
        # ABI 12: the engine's own file operations follow, directly. They are
        # direct callbacks (not file_request) because a core that runs on the
        # MicroPython task would wait for the loop it is blocking.
        self.assertEqual(len(args), 20)
        names = [callback.__name__ for callback in args[16:20]]
        self.assertEqual(names, ["_write_file", "_remove_file",
                                 "_rename_file", "_make_dir"])

    # -- the engine's own files (ABI 12) -----------------------------------

    def _file_test_dir(self, name="doom_save_test"):
        import os
        try:
            os.mkdir(name)
        except OSError:
            pass
        self.engine._config_dir = name
        return name

    def _remove_file_tree(self, name):
        import os
        try:
            for entry in os.listdir(name):
                os.remove(name + "/" + entry)
        except OSError:
            pass
        try:
            os.rmdir(name)
        except OSError:
            pass

    def _read(self, path):
        handle = open(path, "rb")
        try:
            return handle.read()
        finally:
            handle.close()

    def test_the_engine_can_write_replace_and_remove_its_files(self):
        base = self._file_test_dir()
        path = base + "/save.dsg"
        try:
            self.assertEqual(self.engine._write_file(path, 0, b"abcde"), 5)
            self.assertEqual(self._read(path), b"abcde")
            # A shorter save replaces the file; the old tail must not survive.
            self.assertEqual(self.engine._write_file(path, 0, b"xy"), 2)
            self.assertEqual(self._read(path), b"xy")
            # Later chunks seek into the file the first one created.
            self.assertEqual(self.engine._write_file(path, 2, b"Z"), 1)
            self.assertEqual(self._read(path), b"xyZ")
            self.assertEqual(self.engine._write_file(path, 1, b"!"), 1)
            self.assertEqual(self._read(path), b"x!Z")

            self.assertEqual(self.engine._rename_file(path, base + "/other.dsg"),
                             0)
            self.assertFalse(self._exists(path))
            self.assertEqual(self.engine._remove_file(base + "/other.dsg"), 0)
            self.assertFalse(self._exists(base + "/other.dsg"))
            self.assertEqual(self.engine._remove_file(base + "/other.dsg"), -1)

            self.assertEqual(self.engine._make_dir(base + "/sub"), 0)
            self.assertEqual(self.engine._make_dir(base + "/sub"), 0)
            import os
            os.rmdir(base + "/sub")
        finally:
            self._remove_file_tree(base)

    def test_writes_outside_the_apps_directory_are_refused(self):
        base = self._file_test_dir()
        escaped = base + "/../doom_save_test_escape"
        try:
            for path in ("/etc/doom_save_test", "/prefs/other/x",
                         escaped, base + "_other/x"):
                self.assertEqual(self.engine._write_file(path, 0, b"x"), -1)
                self.assertEqual(self.engine._remove_file(path), -1)
                self.assertEqual(self.engine._make_dir(path), -1)
            self.assertEqual(
                self.engine._rename_file(base + "/x",
                                         "/tmp/doom_save_test_rename"), -1)
            self.assertEqual(
                self.engine._rename_file("/tmp/doom_save_test_rename",
                                         base + "/x"), -1)
            # Nothing was created anywhere.
            self.assertFalse(self._exists("/prefs/other"))
            self.assertFalse(self._exists(escaped))
            self.assertFalse(self._exists("/etc/doom_save_test"))
        finally:
            self._remove_file_tree(base)

    def _exists(self, path):
        import os
        try:
            os.stat(path)
            return True
        except OSError:
            return False

    def test_a_portrait_panel_gets_the_frame_rotated(self):
        width, height = self.engine.surface_size(_FakeDisplay(240, 320))
        self.assertEqual((width, height), (doom.GAME_HEIGHT, doom.GAME_WIDTH))

    def test_a_landscape_panel_gets_the_frame_unrotated(self):
        # The fri3d 2026 ends up 320x240 after its rotation, so the core must
        # not transpose: a 320x200 surface is the request.
        width, height = self.engine.surface_size(_FakeDisplay(320, 240))
        self.assertEqual((width, height), (doom.GAME_WIDTH, doom.GAME_HEIGHT))

    def test_a_taller_panel_that_fits_the_frame_gets_it_landscape(self):
        # A desktop window of 320x480 is tall, but it is as wide as the frame:
        # turning the picture on its side there would make the game unreadable
        # for no reason (the display can simply letterbox it).
        for display in (_FakeDisplay(320, 480), _FakeDisplay(480, 800)):
            width, height = self.engine.surface_size(display)
            self.assertEqual((width, height),
                             (doom.GAME_WIDTH, doom.GAME_HEIGHT))
            self.assertIsNone(self.engine.frame_window)

    def test_a_narrower_panel_gets_the_middle_of_the_frame(self):
        # The fri3d 2024 is 296x240: neither orientation holds the frame, so
        # the core keeps the full height and drops the outer 12 columns at each
        # edge. Cropping keeps every remaining pixel sharp; a resample to
        # 296x185 would blur the whole picture to save those 24 pixels.
        width, height = self.engine.surface_size(_FakeDisplay(296, 240))
        self.assertEqual((width, height), (296, 200))
        self.assertEqual(self.engine.frame_window, (12, 0, 296, 200))

    def test_a_square_panel_keeps_the_height_and_crops_the_sides(self):
        width, height = self.engine.surface_size(_FakeDisplay(240, 240))
        self.assertEqual((width, height), (240, 200))
        self.assertEqual(self.engine.frame_window, (40, 0, 240, 200))

    def test_a_short_panel_crops_the_rows_too(self):
        width, height = self.engine.surface_size(_FakeDisplay(320, 180))
        self.assertEqual((width, height), (320, 180))
        self.assertEqual(self.engine.frame_window, (0, 10, 320, 180))

    def test_a_panel_too_small_to_show_the_game_says_so(self):
        with self.assertRaises(RuntimeError) as ctx:
            self.engine.surface_size(_FakeDisplay(120, 120))
        self.assertIn("160x100", str(ctx.exception))
        self.assertIn("120x120", str(ctx.exception))

    def test_a_band_with_pixels_is_copied_and_flushed(self):
        self.engine.start(_fake_wad(), self.surface)
        self.engine._present_band(72, 2, b"\x01\x02\x03\x04")

        start = 72 * SURFACE_WIDTH * 2
        self.assertEqual(bytes(self.surface.buffer[start:start + 4]),
                         b"\x01\x02\x03\x04")
        self.assertEqual(self.surface.invalidated, [1])  # row 72 is in band 1
        self.assertEqual(self.surface.flushed, 1)

    def test_a_band_without_pixels_is_only_flushed(self):
        self.engine.start(_fake_wad(), self.surface)
        before = bytes(self.surface.buffer[0:4])
        self.engine._present_band(0, 72, None)

        self.assertEqual(bytes(self.surface.buffer[0:4]), before)
        self.assertEqual(self.surface.invalidated, [0])
        self.assertEqual(self.surface.flushed, 1)

    def test_a_paused_surface_is_not_flushed(self):
        self.engine.start(_fake_wad(), self.surface)
        self.surface.end()
        self.engine._present_band(0, 72, None)
        self.assertEqual(self.surface.invalidated, [])
        self.assertEqual(self.surface.flushed, 0)

    def test_the_key_queue_encodes_the_press_bit(self):
        self.engine.key(doom.KEY_ESCAPE, True)
        self.engine.key(doom.KEY_ESCAPE, False)
        self.assertEqual(self.engine._poll_key(), doom.KEY_ESCAPE | 0x100)
        self.assertEqual(self.engine._poll_key(), doom.KEY_ESCAPE)
        self.assertEqual(self.engine._poll_key(), -1)

    def test_the_wad_is_read_through_micropython_files(self):
        import os
        path = "doom1.wad"
        if not os.path.exists(path):
            self.skipTest("no WAD installed")
        buffer = bytearray(16)
        read = self.engine._read_file(path, 0, buffer)
        self.assertEqual(read, 16)
        self.assertEqual(self.engine._file_size(path), os.stat(path)[6])
        self.assertEqual(self.engine._file_size("not-a-wad"), -1)
        self.assertEqual(self.engine._read_file("not-a-wad", 0, buffer), -1)

    def test_stop_releases_the_core_and_the_files(self):
        self.engine.start(_fake_wad(), self.surface)
        self.engine.stop()
        self.assertTrue(self.core.stops > 0)
        self.assertEqual(self.engine._files, {})
        self.assertEqual(self.engine._keys, [])

    def test_the_core_can_ask_the_app_to_close(self):
        # ABI 7: the engine cannot close the activity itself, so it asks.
        self.engine.start(_fake_wad(), self.surface)
        self.core.quit = True
        self.engine.tick(1234)
        self.assertTrue(self.engine.quit)

    def test_pausing_drops_the_events_that_were_still_queued(self):
        # Nothing ticks a core while the activity is paused: an event left in
        # the queue would be replayed, a minute later, on resume.
        self.engine.start(_fake_wad(), self.surface)
        self.engine.key(doom.KEY_LEFT, True)
        self.engine.pause()
        self.assertEqual(self.engine._keys, [])

    # -- audio ------------------------------------------------------------

    def test_the_core_mixes_into_the_hosts_buffer(self):
        # The sink itself belongs to NativeActivity; the engine only fills the
        # buffer with its mixer (core_sound.c through the ABI).
        self.engine.start(_fake_wad(), self.surface)
        buffer = bytearray(2048)
        self.engine.audio_mix(buffer)
        self.assertTrue(any(buffer), "the mixer returned silence")


class TestNatmodEngine(unittest.TestCase):
    """The desktop path: the real module's frame, and the band loop."""

    def setUp(self):
        if natmod is None:
            self.skipTest("no native module for this host")
        self._real_prefs_dir = doom.prefs_dir
        self._real_require_ram = doom._require_ram
        doom.prefs_dir = lambda: "/prefs/com.micropythonos.doom"
        # The zone check reads the device's real PSRAM; a fake mpos_core must
        # not depend on how much the host running the test has free.
        doom._require_ram = lambda size: None

    def tearDown(self):
        doom.prefs_dir = self._real_prefs_dir
        doom._require_ram = self._real_require_ram

    def test_the_module_is_found_from_the_app_directory(self):
        # AppManager keeps the app directory on sys.path only while it imports
        # the activity, then restores it. On a badge the native module is
        # therefore not importable by bare name unless the engine adds the
        # directory find_engine found it in.
        if natmod is None:
            self.skipTest("no native module for this host")
        saved_path = sys.path[:]
        saved_module = sys.modules.pop("module_x64", None)
        saved_cache = sys.modules.pop(doom._NATMOD_CACHE, None)
        try:
            for directory in (APP_DIR, absolute(APP_DIR)):
                while directory in sys.path:
                    sys.path.remove(directory)
            engine = doom._NatmodEngine()
            self.assertIsNotNone(engine._doom)
        finally:
            sys.path[:] = saved_path
            sys.modules.pop(doom._NATMOD_CACHE, None)
            if saved_cache is not None:
                sys.modules[doom._NATMOD_CACHE] = saved_cache
            if saved_module is not None:
                sys.modules["module_x64"] = saved_module

    def test_the_module_is_reused_across_launches(self):
        # AppManager re-executes the activity file and drops the app's modules
        # from sys.modules between launches, and the PSRAM loader can only
        # commit the native code once per boot. The engine keeps the module in
        # a sys.modules entry that outlives both.
        if natmod is None:
            self.skipTest("no native module for this host")
        first = doom._NatmodEngine()
        saved_module = sys.modules.pop("module_x64", None)
        saved_cache = sys.modules.get(doom._NATMOD_CACHE)
        try:
            second = doom._NatmodEngine()
            self.assertIs(second._doom, first._doom)
        finally:
            if saved_cache is not None:
                sys.modules[doom._NATMOD_CACHE] = saved_cache
            if saved_module is not None:
                sys.modules["module_x64"] = saved_module

    def test_the_surface_is_the_frame_or_its_rotation(self):
        # The module presents the same shapes the core does, so the desktop
        # asks for the same surface as the badge: a 320x200 window gets the
        # frame, a 240x320 one its quarter turn.
        if natmod is None:
            self.skipTest("no native module for this host")
        engine = doom._NatmodEngine()
        self.assertEqual(engine.surface_size(_FakeDisplay(320, 240)),
                         (doom.GAME_WIDTH, doom.GAME_HEIGHT))
        self.assertEqual(engine.surface_size(_FakeDisplay(240, 320)),
                         (doom.GAME_HEIGHT, doom.GAME_WIDTH))

    def test_the_module_can_ask_to_close_the_app(self):
        if natmod is None:
            self.skipTest("no native module for this host")

        class _Engine:
            def __init__(self):
                self.ticks = 0

            def tick(self, now):
                self.ticks += 1

            def quit_requested(self):
                return True

        presented = []

        class _Surface:
            rows_per_band = 10

            def present_all(self, render):
                presented.append(True)

        engine = doom._NatmodEngine()
        engine._doom = _Engine()
        engine._surface = _Surface()
        engine.tick(time.ticks_ms())

        self.assertTrue(engine.quit)
        # Nothing is drawn once the engine has asked to close.
        self.assertEqual(presented, [])

    def test_start_hands_the_surface_to_the_module(self):
        if natmod is None:
            self.skipTest("no native module for this host")

        class _Engine:
            def __init__(self):
                self.created = None
                self.surface_args = None

            def create(self, wad, mb, config_dir=None):
                self.created = (wad, mb, config_dir)

            def surface(self, *args):
                self.surface_args = args

        engine = doom._NatmodEngine()
        module = _Engine()
        engine._doom = module
        engine._zone_supported = False
        surface = _FakeSurface(width=doom.GAME_WIDTH, height=doom.GAME_HEIGHT)
        engine.start(doom._WadSource("doom1.wad", 10, path="doom1.wad"), surface)

        self.assertEqual(module.created, ("doom1.wad", doom.ZONE_MB,
                                          "/prefs/com.micropythonos.doom"))
        # The module converts and flushes band by band, exactly like the core:
        # it gets the buffer, its shape, the band height and one callback.
        self.assertEqual(
            module.surface_args,
            (surface.buffer, doom.GAME_WIDTH, doom.GAME_HEIGHT,
             surface.rows_per_band, engine._present))
        self.assertTrue(callable(module.surface_args[4]))

    def test_a_session_takes_its_zone_from_the_c_heap(self):
        # A 3MB zone on the GC heap makes every collection scan it (~1s on a
        # badge), so a host with mpos_core hands the module its own buffer and
        # frees it again when the session ends.
        class _Core:
            def __init__(self):
                self.zone = "zone-buffer"
                self.freed = []
                self.asked = []

            def buffer(self, size):
                self.asked.append(size)
                return self.zone

            def buffer_free(self, buffer):
                self.freed.append(buffer)

        class _Engine:
            def __init__(self):
                self.created = None
                self.destroyed = 0

            def create(self, wad, mb, config_dir=None, zone=None):
                self.created = (wad, mb, config_dir, zone)

            def surface(self, *args):
                pass

            def destroy(self):
                self.destroyed += 1

        core = _Core()
        saved = sys.modules.get("mpos_core")
        sys.modules["mpos_core"] = core
        try:
            engine = doom._NatmodEngine()
            module = _Engine()
            engine._doom = module
            engine._zone_supported = True
            surface = _FakeSurface(width=doom.GAME_WIDTH,
                                   height=doom.GAME_HEIGHT)
            engine.start(
                doom._WadSource("doom1.wad", 10, path="doom1.wad"), surface)
            self.assertEqual(core.asked, [doom.ZONE_BYTES])
            self.assertEqual(module.created[3], core.zone)

            engine.stop()
            self.assertEqual(module.destroyed, 1)
            self.assertEqual(core.freed, [core.zone])
            self.assertIsNone(engine._zone)
        finally:
            if saved is not None:
                sys.modules["mpos_core"] = saved
            else:
                sys.modules.pop("mpos_core", None)

    def test_a_zone_is_returned_when_the_engine_fails_to_start(self):
        class _Core:
            def __init__(self):
                self.zone = "zone-buffer"
                self.freed = []

            def buffer(self, size):
                return self.zone

            def buffer_free(self, buffer):
                self.freed.append(buffer)

        class _Engine:
            def __init__(self):
                self.destroyed = 0

            def create(self, *args):
                raise RuntimeError("no WAD in the engine's zone")

            def destroy(self):
                self.destroyed += 1

        core = _Core()
        saved = sys.modules.get("mpos_core")
        sys.modules["mpos_core"] = core
        try:
            engine = doom._NatmodEngine()
            engine._doom = _Engine()
            engine._zone_supported = True
            surface = _FakeSurface(width=doom.GAME_WIDTH,
                                   height=doom.GAME_HEIGHT)
            with self.assertRaises(RuntimeError):
                engine.start(
                    doom._WadSource("doom1.wad", 10, path="doom1.wad"),
                    surface)
            self.assertEqual(engine._doom.destroyed, 1)
            self.assertEqual(core.freed, [core.zone])
            self.assertIsNone(engine._zone)
        finally:
            if saved is not None:
                sys.modules["mpos_core"] = saved
            else:
                sys.modules.pop("mpos_core", None)

    def test_a_zone_is_kept_when_the_engine_cannot_be_torn_down(self):
        class _Core:
            def __init__(self):
                self.freed = []

            def buffer(self, size):
                return "zone-buffer"

            def buffer_free(self, buffer):
                self.freed.append(buffer)

        class _Engine:
            def destroy(self):
                raise RuntimeError("still running")

            def surface(self, *args):
                pass

        core = _Core()
        saved = sys.modules.get("mpos_core")
        sys.modules["mpos_core"] = core
        try:
            engine = doom._NatmodEngine()
            engine._doom = _Engine()
            engine._zone_supported = True
            engine._zone = "zone-buffer"
            engine.stop()
            # Freeing a buffer the engine still points at corrupts the next
            # session; a leak is the safe failure.
            self.assertEqual(core.freed, [])
        finally:
            if saved is not None:
                sys.modules["mpos_core"] = saved
            else:
                sys.modules.pop("mpos_core", None)

    def test_a_module_without_destroy_keeps_the_gc_heap_path(self):
        # An older module copy cannot free a zone and still returns to its
        # title screen on a second create(): no buffer is handed to it.
        class _Engine:
            def __init__(self):
                self.created = None

            def create(self, wad, mb, config_dir=None):
                self.created = (wad, mb, config_dir)

            def surface(self, *args):
                pass

        core = sys.modules.get("mpos_core")
        saved = core
        sys.modules.pop("mpos_core", None)
        try:
            engine = doom._NatmodEngine()
            engine._doom = _Engine()
            surface = _FakeSurface(width=doom.GAME_WIDTH,
                                   height=doom.GAME_HEIGHT)
            engine.start(
                doom._WadSource("doom1.wad", 10, path="doom1.wad"), surface)
            self.assertIsNone(engine._zone)
            self.assertEqual(len(engine._doom.created), 3)
        finally:
            if saved is not None:
                sys.modules["mpos_core"] = saved

    def test_the_module_mixes_into_the_hosts_buffer(self):
        if natmod is None:
            self.skipTest("no native module for this host")

        class _Engine:
            def __init__(self):
                self.mixed = 0

            def audio_mix(self, buffer):
                self.mixed += 1
                for index in range(len(buffer)):
                    buffer[index] = 7
                return len(buffer) // 2

        engine = doom._NatmodEngine()
        engine._doom = _Engine()
        buffer = bytearray(64)
        engine.audio_mix(buffer)
        self.assertEqual(engine._doom.mixed, 1)
        self.assertTrue(all(value == 7 for value in buffer))

    def test_a_presented_band_is_invalidated_and_flushed(self):
        engine = doom._NatmodEngine()
        surface = _FakeSurface(width=doom.GAME_WIDTH, height=doom.GAME_HEIGHT)
        surface.panel_width = 320
        surface.panel_height = 240
        engine._surface = surface

        engine._present_band(surface.rows_per_band, surface.rows_per_band)
        self.assertEqual(surface.invalidated, [1])
        self.assertEqual(surface.flushed, 1)

    def test_stopping_clears_the_surface_and_the_callback(self):
        if natmod is None:
            self.skipTest("no native module for this host")

        class _Engine:
            def surface(self, *args):
                self.cleared = args[0] is None

        engine = doom._NatmodEngine()
        module = _Engine()
        engine._doom = module
        engine._present = lambda y, rows: None
        engine.stop()
        self.assertTrue(module.cleared)
        self.assertIsNone(engine._present)


class _FakePlatform:
    """Just the naming call the Doom lookup makes on mpos.platform."""

    def __init__(self, names):
        self._names = list(names)

    def engine_names(self):
        return list(self._names)


class _Intent:
    def __init__(self, extras=None):
        self.extras = extras if extras is not None else {}


class TestEngineSelection(unittest.TestCase):
    """The engine lookup: platform default, explicit kind, and no fallback."""

    def setUp(self):
        self._real_platform = doom.mpos_platform
        self._real_app_directory = doom._app_directory
        self.directory = "test-doom-engines"
        try:
            for name in os.listdir(self.directory):
                os.remove(self.directory + "/" + name)
        except OSError:
            os.mkdir(self.directory)
        doom._app_directory = lambda: self.directory
        doom.mpos_platform = _FakePlatform(
            ["esp32s3.xip", "module_xtensawin.mpy"])

    def tearDown(self):
        doom.mpos_platform = self._real_platform
        doom._app_directory = self._real_app_directory
        try:
            for name in os.listdir(self.directory):
                os.remove(self.directory + "/" + name)
            os.rmdir(self.directory)
        except OSError:
            pass

    def _install(self, name):
        with open(self.directory + "/" + name, "wb") as output:
            output.write(b"engine")

    def test_the_platform_default_keeps_its_order(self):
        self._install("esp32s3.xip")
        self._install("module_xtensawin.mpy")
        self.assertEqual(doom.find_engine()[1], "esp32s3.xip")

    def test_core_selects_only_the_xip(self):
        self._install("esp32s3.xip")
        self._install("module_xtensawin.mpy")
        path, name = doom.find_engine("core")
        self.assertEqual(name, "esp32s3.xip")
        self.assertTrue(path.endswith("esp32s3.xip"))

    def test_natmod_selects_only_the_module(self):
        self._install("esp32s3.xip")
        self._install("module_xtensawin.mpy")
        path, name = doom.find_engine("natmod")
        self.assertEqual(name, "module_xtensawin.mpy")
        self.assertTrue(path.endswith("module_xtensawin.mpy"))

    def test_a_missing_requested_engine_raises_instead_of_falling_back(self):
        self._install("esp32s3.xip")
        with self.assertRaises(RuntimeError) as raised:
            doom.find_engine("natmod")
        self.assertIn("PSRAM natmod", str(raised.exception))
        self.assertIn("not installed", str(raised.exception))

        os.remove(self.directory + "/esp32s3.xip")
        self._install("module_xtensawin.mpy")
        with self.assertRaises(RuntimeError):
            doom.find_engine("core")

    def test_an_unknown_engine_kind_is_rejected(self):
        self._install("esp32s3.xip")
        with self.assertRaises(RuntimeError) as raised:
            doom.find_engine("wrong-engine")
        self.assertIn("unknown Doom engine", str(raised.exception))
        with self.assertRaises(RuntimeError) as raised:
            doom._make_engine("wrong-engine")
        self.assertIn("unknown Doom engine", str(raised.exception))

    def test_available_engines_lists_what_is_installed(self):
        self.assertEqual(doom.available_engines(), [])
        self._install("esp32s3.xip")
        self.assertEqual(doom.available_engines(), ["core"])
        self._install("module_xtensawin.mpy")
        self.assertEqual(doom.available_engines(), ["core", "natmod"])
        os.remove(self.directory + "/esp32s3.xip")
        self.assertEqual(doom.available_engines(), ["natmod"])

    def _engine_on_platform(self, platform, installed):
        self._install(installed)
        real_sys = doom.sys
        real_core = doom._CoreEngine
        real_natmod = doom._NatmodEngine

        class FakeSys:
            pass

        class FakeCore:
            kind = "core"

            def __init__(self, preferred=None):
                self.preferred = preferred

        class FakeNatmod:
            kind = "natmod"

            def __init__(self, preferred=None):
                self.preferred = preferred

        FakeSys.platform = platform
        doom.sys = FakeSys()
        doom._CoreEngine = FakeCore
        doom._NatmodEngine = FakeNatmod
        try:
            return doom._make_engine()
        finally:
            doom.sys = real_sys
            doom._CoreEngine = real_core
            doom._NatmodEngine = real_natmod

    def test_a_lone_natmod_is_used_on_a_badge(self):
        engine = self._engine_on_platform("esp32", "module_xtensawin.mpy")
        self.assertEqual(engine.kind, "natmod")
        self.assertEqual(engine.preferred, "natmod")

    def test_a_lone_core_is_used_on_a_desktop(self):
        engine = self._engine_on_platform("linux", "esp32s3.xip")
        self.assertEqual(engine.kind, "core")
        self.assertEqual(engine.preferred, "core")


class TestEngineChooser(unittest.TestCase):
    """The demo chooser appears only when the package carries both engines."""

    def setUp(self):
        self._real_display = mpos.ui.main_display
        self._real_native_display = native_activity.NativeDisplay
        self._real_available = doom.available_engines
        self._real_make = doom._make_engine
        self._real_prepare_wad = doom.prepare_wad
        self._real_prefs_dir = doom.prefs_dir
        mpos.ui.main_display = _FakeDisplay(240, 320)
        native_activity.NativeDisplay = _FakeSurface
        doom.prefs_dir = lambda: "/prefs/com.micropythonos.doom"
        doom.prepare_wad = lambda intent, loading: _fake_wad()
        self.preferences = []
        self.activity = None

    def tearDown(self):
        if self.activity is not None:
            if self.activity._chooser:
                self.activity._clear_chooser()
            self.activity._chooser_visible = False
            mpos.ui.task_handler.remove_event_cb(self.activity._drawframe)
            self.activity.onStop(None)
            self.activity._clear_hint()
        doom.available_engines = self._real_available
        doom._make_engine = self._real_make
        doom.prepare_wad = self._real_prepare_wad
        doom.prefs_dir = self._real_prefs_dir
        native_activity.NativeDisplay = self._real_native_display
        mpos.ui.main_display = self._real_display

    def _start(self, kinds=("core", "natmod"), extras=None, real_engine=False):
        doom.available_engines = lambda: list(kinds)
        if real_engine:
            doom._make_engine = self._real_make
        else:
            def make(preferred=None):
                engine = _FakeEngine()
                engine.name = preferred if preferred is not None else "fake"
                self.preferences.append(preferred)
                return engine
            doom._make_engine = make
        self.activity = doom.Doom()
        if extras is not None:
            self.activity.intent = _Intent(extras)
        self.activity.onCreate()

    def _labels(self, buttons):
        return [button.get_child(0).get_text() for button in buttons]

    def test_two_engines_show_the_chooser_with_xip_first(self):
        self._start()
        self.assertTrue(self.activity._chooser_visible)
        self.assertIsNone(self.activity.engine)
        _column, buttons = self.activity._chooser
        self.assertEqual(self._labels(buttons), ["Flash XIP", "PSRAM natmod"])
        self.assertEqual(buttons[0].get_height(), buttons[1].get_height())
        self.assertIs(lv.group_get_default().get_focused(), buttons[0])

    def test_a_resume_while_the_chooser_is_visible_keeps_waiting(self):
        # Returning to the activity must not start the default engine behind
        # the chooser's back: the player still has to pick one.
        self._start()
        self.assertTrue(self.activity._chooser_visible)
        self.activity.onResume(self.activity.screen)
        self.assertTrue(self.activity._chooser_visible)
        self.assertIsNone(self.activity.engine)
        self.assertEqual(self.preferences, [])

    def test_one_engine_skips_the_chooser(self):
        self._start(kinds=("core",))
        self.assertFalse(self.activity._chooser_visible)
        self.assertEqual(self.preferences, [None])
        self.assertIsNotNone(self.activity.engine)

    def test_the_xip_button_starts_the_core_engine(self):
        self._start()
        self.activity._choose_engine("core")
        self.assertFalse(self.activity._chooser_visible)
        self.assertEqual(self.preferences, ["core"])
        self.assertEqual(self.activity.get_stats()["engine"], "core")

    def test_the_natmod_button_starts_the_native_engine(self):
        self._start()
        self.activity._choose_engine("natmod")
        self.assertFalse(self.activity._chooser_visible)
        self.assertEqual(self.preferences, ["natmod"])
        self.assertEqual(self.activity.get_stats()["engine"], "natmod")

    def test_an_explicit_intent_bypasses_the_chooser(self):
        self._start(extras={"engine": "core"})
        self.assertFalse(self.activity._chooser_visible)
        self.assertEqual(self.preferences, ["core"])

    def test_an_invalid_intent_value_is_an_error(self):
        self._start(extras={"engine": "wrong-engine"}, real_engine=True)
        self.assertFalse(self.activity._chooser_visible)
        self.assertIsNotNone(self.activity.error)
        self.assertIn("unknown Doom engine", str(self.activity.error))

    def test_back_leaves_the_chooser(self):
        self._start()
        self.assertFalse(self.activity.onBackPressed(None))
        self.activity._choose_engine("core")
        self.assertTrue(self.activity.onBackPressed(None))

    def test_the_chooser_is_not_repeated_for_the_activity(self):
        self._start()
        self.activity._choose_engine("core")
        self.activity.onPause(None)
        self.activity.onResume(None)
        self.assertFalse(self.activity._chooser_visible)
        self.assertEqual(self.preferences, ["core"])

    def test_the_engine_is_named_before_the_controls_hint(self):
        self._start(extras={"engine": "natmod"})
        self.assertIn("PSRAM natmod", self.activity.hint.get_text())
        self.activity.on_frame(time.ticks_add(
            self.activity._engine_hint_until, 1))
        self.assertEqual(self.activity.hint.get_text(), doom.HINT_TEXT)


class TestDoomOnAHostWithoutAnEngine(unittest.TestCase):

    def setUp(self):
        self._real_display = mpos.ui.main_display
        self._real_make = doom._make_engine
        self._real_native_display = native_activity.NativeDisplay
        self._real_prefs_dir = doom.prefs_dir
        doom.prefs_dir = lambda: "/prefs/com.micropythonos.doom"
        mpos.ui.main_display = _FakeDisplay(240, 320)
        native_activity.NativeDisplay = _FakeSurface
        self.activity = doom.Doom()
        # setContentView resumes the activity, which would boot the real engine;
        # these tests decide when the engine is picked.
        self.activity._started = True
        self.activity.onCreate()

    def tearDown(self):
        doom._make_engine = self._real_make
        doom.prefs_dir = self._real_prefs_dir
        native_activity.NativeDisplay = self._real_native_display
        mpos.ui.main_display = self._real_display
        self.activity._clear_hint()

    def _start_with(self):
        self.activity._started = False

    def test_the_engine_is_chosen_per_host(self):
        # A WAD that exists on any checkout: the unpacked doom1.wad is a
        # developer artefact (gitignored), so give the launch one of our own.
        path = "test-engine-choice.wad"
        with open(path, "wb") as f:
            f.write(b"IWAD")
        fake = _FakeEngine()
        doom._make_engine = lambda preferred=None: fake
        real_find_wad = doom.find_wad
        doom.find_wad = lambda intent=None: path
        self._start_with()
        try:
            self.activity.onResume(None)
        finally:
            doom.find_wad = real_find_wad
            os.remove(path)
        self.assertIs(self.activity.get_stats()["engine"], "fake")
        self.assertEqual(fake.started[0][0].name, path)
        self.activity.onPause(None)

    def test_a_firmware_without_the_core_says_so(self):
        def unavailable(preferred=None):
            raise RuntimeError("no Doom engine in this firmware (no mpos_core)")

        doom._make_engine = unavailable
        self._start_with()
        self.activity.onResume(None)
        self.assertIsNotNone(self.activity.error)
        self.assertIn("no Doom engine", self.activity.hint.get_text())
        self.assertFalse(self.activity.onBackPressed(None))
        # A message stays on screen; it is not the six-second hint.
        self.assertEqual(self.activity._hint_until, 0)
        self.activity._expire_hint(time.ticks_add(time.ticks_ms(), 60000))
        self.assertIsNotNone(self.activity.hint)

    def test_a_ram_refusal_offers_ok_and_back(self):
        def refuse(intent, loading):
            raise RuntimeError("not enough free RAM for Doom's 3072 KB")

        doom._make_engine = lambda preferred=None: _FakeEngine()
        real_prepare = doom.prepare_wad
        doom.prepare_wad = refuse
        self._start_with()
        try:
            self.activity.onResume(None)
        finally:
            doom.prepare_wad = real_prepare
        self.assertIsNone(self.activity.error)
        self.assertFalse(self.activity.onBackPressed(None))
        self.assertIn("3072 KB", self.activity.hint.get_text())
        closed = []
        self.activity.finish = lambda: closed.append(True)
        ok = lv.group_get_default().get_focused()
        self.assertEqual(ok.get_child(0).get_text(), "OK")
        ok.send_event(lv.EVENT.CLICKED, None)
        self.assertEqual(closed, [True])

    def test_a_missing_wad_says_so(self):
        doom._make_engine = lambda preferred=None: _FakeEngine()
        self._real_find_wad = doom.find_wad
        self._real_wad_zip = doom._wad_zip
        doom.find_wad = lambda intent=None: None
        doom._wad_zip = lambda: None
        self._start_with()
        try:
            self.activity.onResume(None)
        finally:
            doom.find_wad = self._real_find_wad
            doom._wad_zip = self._real_wad_zip
        self.assertIsNone(self.activity.error)
        self.assertIn("WAD", self.activity.hint.get_text())
        # Nothing to tick: the frame loop must not touch a missing engine.
        self.activity._drawframe()


class TestDoomActivity(unittest.TestCase):
    """The shared half: keys, touch, pause/resume. The engine is faked."""

    def setUp(self):
        self._real_display = mpos.ui.main_display
        self._real_native_display = native_activity.NativeDisplay
        self._real_pointer_xy = InputManager.pointer_xy
        self._real_button_keys = InputManager._button_keys
        mpos.ui.main_display = _FakeDisplay(240, 320)
        native_activity.NativeDisplay = _FakeSurface
        self.activity = doom.Doom()
        # onCreate ends in setContentView, which resumes the activity; these
        # tests supply an engine of their own instead of booting one.
        self.activity._started = True
        self.activity.onCreate()
        self.engine = _FakeEngine()
        self.activity.engine = self.engine
        self.activity._surface = _FakeSurface()
        self.activity._rotated = True
        self.activity._started = True
        self.activity._paused = False
        # The harness stands in for a session whose engine already started.
        self.activity._ready = True
        self.activity._wad = doom._WadSource("doom1.wad", 10, path="doom1.wad")

    def tearDown(self):
        mpos.ui.task_handler.remove_event_cb(self.activity._drawframe)
        self.activity._clear_hint()
        native_activity.NativeDisplay = self._real_native_display
        mpos.ui.main_display = self._real_display
        InputManager.pointer_xy = self._real_pointer_xy
        InputManager._button_keys = self._real_button_keys

    # -- the screen belongs to the game ---------------------------------

    def test_the_game_is_immersive_and_its_hint_fits_on_one_line(self):
        self.assertFalse(doom.Doom.system_gestures_enabled)
        self.assertTrue("\n" not in doom.HINT_TEXT)

    def test_the_os_back_does_not_close_the_game(self):
        # A fri3d 2024 badge maps X to ESC and its board driver calls
        # back_screen() for it; the activity has to keep the stack as it is or
        # the first X press ends the game.
        activity = doom.Doom()
        self.assertTrue(activity.onBackPressed(None))
        saved_stack = view.screen_stack
        saved_disabled = (InputManager._back_screen_disabled,
                          InputManager._back_screen_cb)
        saved_drawer = topmenu.drawer_open
        try:
            InputManager.set_back_screen_disabled(False)
            topmenu.drawer_open = False
            view.screen_stack = [("launcher", None, None, None),
                                 (activity, None, None, None)]
            self.assertTrue(view.back_screen())
            self.assertEqual(len(view.screen_stack), 2,
                             "back popped the game off the stack")
        finally:
            view.screen_stack = saved_stack
            (InputManager._back_screen_disabled,
             InputManager._back_screen_cb) = saved_disabled
            topmenu.drawer_open = saved_drawer

    def test_the_touch_map_is_a_hint_and_goes_away(self):
        class _Overlay:
            def __init__(self):
                self.visible = True
                self.calls = []

            def set_visible(self, visible):
                self.visible = visible
                self.calls.append(visible)

        overlay = _Overlay()
        self.activity.overlay = overlay
        self.activity._overlay_until = time.ticks_add(time.ticks_ms(), 1)
        self.activity.on_frame(time.ticks_add(time.ticks_ms(), 50))
        self.assertFalse(overlay.visible, "the map did not hide")
        self.assertEqual(self.activity._overlay_until, 0)

        # Opening the menu brings it back for another few seconds.
        self.activity.on_key_event(ord("y"))
        self.assertTrue(overlay.visible)
        self.assertTrue(self.activity._overlay_until > 0)

    # -- buttons ----------------------------------------------------------

    def test_enter_selects_and_uses(self):
        self.activity.on_key_event(lv.KEY.ENTER)
        # ENTER is event-driven (a menu acts on the keydown), so it taps. USE is
        # state-driven and stays held: the engine drains its whole queue in one
        # frame, so a release straight after the press would cancel it before
        # the tic is built and the door would never open.
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ENTER, True), (doom.KEY_ENTER, False),
            (doom.KEY_USE, True),
        ])
        self.assertIn(doom.KEY_USE, self.activity.holds.held())

    def test_a_one_button_pad_fires_with_its_only_button(self):
        # A pad whose buttons are Enter, Escape or Next/Prev and nothing else
        # has no fire key of its own (see InputManager.button_keys), so its one
        # action button fires as well as using and confirming.
        InputManager._button_keys = (lv.KEY.ENTER,)
        self.activity.on_key_event(lv.KEY.ENTER)
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ENTER, True), (doom.KEY_ENTER, False),
            (doom.KEY_USE, True), (doom.KEY_FIRE, True),
        ])

    def test_a_badge_keeps_use_and_fire_on_their_own_buttons(self):
        # The fri3d badges declare "B", so Enter stays the use button: opening
        # a door must not also shoot it. (tearDown puts the board back.)
        InputManager._button_keys = (ord("B"), lv.KEY.ENTER, lv.KEY.ESC)
        self.activity.on_key_event(lv.KEY.ENTER)
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ENTER, True), (doom.KEY_ENTER, False),
            (doom.KEY_USE, True),
        ])
        self.assertFalse(self.activity.holds.is_held(doom.KEY_FIRE))

    def test_a_one_button_pad_does_not_fire_in_a_menu(self):
        # In a menu the one button is Enter, the only key Doom's menus take; a
        # shot there would only waste ammo. The touch menu band closes it.
        InputManager._button_keys = (lv.KEY.ESC,)
        self.engine.menu = True
        self.activity.on_key_event(lv.KEY.ESC)
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ENTER, True), (doom.KEY_ENTER, False),
            (doom.KEY_USE, True),
        ])
        self.assertFalse(self.activity.holds.is_held(doom.KEY_FIRE))

    def test_the_a_letter_uses_like_enter(self):
        # A keyboard's "A" is the badge's use button; both open doors and both
        # select in a menu.
        self.activity.on_key_event(ord("a"))
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ENTER, True), (doom.KEY_ENTER, False),
            (doom.KEY_USE, True),
        ])
        self.assertTrue(self.activity.holds.is_held(doom.KEY_USE))

    def test_fire_button_is_held_and_then_released(self):
        self.activity.on_key_event(ord("B"))
        # Fire also confirms: Doom's menus and its save-name prompt only take
        # Enter, and a gamepad has one action button.
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ENTER, True), (doom.KEY_ENTER, False),
            (doom.KEY_FIRE, True),
        ])
        self.assertIn(doom.KEY_FIRE, self.activity.holds.held())

        # A repeat within the hold window must not send a second press.
        self.activity.on_key_event(ord("B"))
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ENTER, True), (doom.KEY_ENTER, False),
            (doom.KEY_FIRE, True),
        ])

    def test_arrow_keys_turn_into_doom_arrows(self):
        self.activity.on_key_event(lv.KEY.LEFT)
        self.activity.on_key_event(lv.KEY.RIGHT)
        self.assertEqual(self.engine.keys, [
            (doom.KEY_LEFT, True), (doom.KEY_RIGHT, True),
        ])

    def test_the_badges_fire_letter_does_not_also_turn(self):
        # The fri3d 2026 expander reports B as NEXT *and* as the letter "B",
        # the letter first and in the same input read (LVGL takes NEXT for
        # focus tabbing, so the letter is how the app hears it). One button,
        # one action: firing must not turn as well.
        self.activity.on_key_event(ord("B"))
        self.activity.on_key_event(lv.KEY.NEXT)
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ENTER, True), (doom.KEY_ENTER, False),
            (doom.KEY_FIRE, True),
        ])
        self.assertFalse(self.activity.holds.is_held(doom.KEY_RIGHT))

    def test_the_badges_menu_letter_does_not_also_turn(self):
        # Same for Y, which is PREV plus the letter and would otherwise step
        # the menu cursor as well as open it.
        self.activity.on_key_event(ord("Y"))
        self.activity.on_key_event(lv.KEY.PREV)
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ESCAPE, True), (doom.KEY_ESCAPE, False),
        ])
        self.assertFalse(self.activity.holds.is_held(doom.KEY_LEFT))

    def test_a_bare_next_still_turns(self):
        # Keypads whose buttons only send NEXT/PREV keep turning with them.
        self.activity.on_key_event(lv.KEY.NEXT)
        self.assertEqual(self.engine.keys, [(doom.KEY_RIGHT, True)])

    def test_a_letter_only_suppresses_the_read_it_came_in(self):
        # The flag lives for one frame: a later, unrelated NEXT must still turn.
        self.activity.on_key_event(ord("B"))
        self.activity.on_frame(time.ticks_ms())
        self.activity.on_key_event(lv.KEY.NEXT)
        self.assertTrue(self.activity.holds.is_held(doom.KEY_RIGHT))

    def test_escape_opens_the_menu(self):
        self.activity.on_key_event(lv.KEY.ESC)
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ESCAPE, True), (doom.KEY_ESCAPE, False),
        ])

    def test_y_opens_the_doom_menu(self):
        # Esc is the OS "back" key on the desktop and on the 2026 badge, so Y is
        # Doom's own menu.
        self.activity.on_key_event(ord("y"))
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ESCAPE, True), (doom.KEY_ESCAPE, False),
        ])

    def test_a_keypad_press_is_released_on_the_next_frame(self):
        # A keypad reports presses and no releases, so the frame loop lets a
        # direction go when nobody refreshed it.
        self.activity.on_key_event(lv.KEY.LEFT)
        # Pretend the keypad reports the key up: the frame loop then lets go
        # once the press has outlived its one-tic minimum.
        self.activity.holds.source = lambda: ()
        self.activity.holds.held()[doom.KEY_LEFT][lv.KEY.LEFT][2] = (
            time.ticks_add(time.ticks_ms(), -1000))
        self.activity._next_frame_ms = 0
        self.activity._drawframe()

        self.assertIn((doom.KEY_LEFT, False), self.engine.keys)
        self.assertEqual(doom.KEY_LEFT in self.activity.holds.held(), False)

    def test_a_pointer_holds_a_key_until_it_is_released(self):
        # A finger or mouse button that does not move sends no PRESSING, so a
        # held direction must not expire while the pointer is still down.
        x, y = self._panel(240, 180)
        self._touch(lv.EVENT.PRESSED, x, y)          # fire band
        self.activity.holds.tick(time.ticks_add(time.ticks_ms(), 10000))
        self.assertIn(doom.KEY_FIRE, self.activity.holds.held())
        self.assertEqual(self.engine.keys, [
            (doom.KEY_FIRE, True), (doom.KEY_ENTER, True),
            (doom.KEY_ENTER, False),
        ])

        self._touch(lv.EVENT.RELEASED, x, y)
        self.assertEqual(self.engine.keys, [
            (doom.KEY_FIRE, True), (doom.KEY_ENTER, True),
            (doom.KEY_ENTER, False), (doom.KEY_FIRE, False)])

    # -- touch ------------------------------------------------------------

    def test_the_game_asks_for_every_finger_the_panel_reports(self):
        # A multi-point panel would otherwise hand Doom one finger at a time.
        self.assertTrue(doom.Doom.touch_fingers)

    def _touch(self, code, x, y):
        InputManager.pointer_xy = staticmethod(lambda: (x, y))
        self.activity.on_pointer(code, x, y)

    def _panel(self, sx, sy):
        """Game point -> panel point: the inverse of the core's rotation."""
        return (self.activity._surface._image_x + (SURFACE_WIDTH - 1 - sy),
                self.activity._surface._image_y + sx)

    def _touch_game(self, code, sx, sy):
        x, y = self._panel(sx, sy)
        self._touch(code, x, y)

    def test_the_joystick_turns_and_walks_with_the_drag(self):
        self._touch_game(lv.EVENT.PRESSED, 80, 100)
        # Anchored, not a fixed pad: the press alone asks for no direction.
        self.assertEqual(self.engine.keys, [])

        self._touch_game(lv.EVENT.PRESSING, 40, 100)
        self.assertEqual(self.engine.keys, [(doom.KEY_LEFT, True)])

        # Dragging towards Doom's top walks forward and drops the turn.
        self._touch_game(lv.EVENT.PRESSING, 80, 40)
        self.assertEqual(self.engine.keys, [
            (doom.KEY_LEFT, True), (doom.KEY_LEFT, False),
            (doom.KEY_UP, True),
        ])

        self._touch_game(lv.EVENT.RELEASED, 80, 40)
        self.assertEqual(self.engine.keys[-1], (doom.KEY_UP, False))
        self.assertEqual(self.activity.holds.held(), {})

    def test_the_joystick_ignores_a_drag_inside_the_deadzone(self):
        self._touch_game(lv.EVENT.PRESSED, 80, 100)
        self._touch_game(lv.EVENT.PRESSING, 86, 106)
        self.assertEqual(self.engine.keys, [])
        self.assertEqual(self.activity.holds.held(), {})

    def test_a_short_drag_already_turns(self):
        # The stick is relative to the thumb, so it has to answer a small
        # movement: a deliberate turn is a few pixels, not a full swipe.
        self._touch_game(lv.EVENT.PRESSED, 80, 100)
        self._touch_game(
            lv.EVENT.PRESSING, 80 + self.activity.zones.deadzone + 1, 100)
        self.assertEqual(self.engine.keys, [(doom.KEY_RIGHT, True)])

    def test_the_fire_band_holds_fire_while_pressed(self):
        self._touch_game(lv.EVENT.PRESSED, 240, 180)
        # The same press confirms, so a save name can be accepted without a
        # keyboard.
        self.assertEqual(self.engine.keys, [
            (doom.KEY_FIRE, True), (doom.KEY_ENTER, True),
            (doom.KEY_ENTER, False),
        ])
        self.assertIn(doom.KEY_FIRE, self.activity.holds.held())

        self._touch_game(lv.EVENT.RELEASED, 240, 180)
        self.assertEqual(self.engine.keys[-1], (doom.KEY_FIRE, False))
        self.assertEqual(self.activity.holds.held(), {})

    def test_two_thumbs_walk_and_fire_at_once(self):
        # The left thumb owns the joystick, the right one the fire band: both
        # keys are held, and lifting one does not let go of the other.
        self.activity.on_touch_finger(
            0, lv.EVENT.PRESSED, *self._panel(80, 100))
        self.activity.on_touch_finger(
            1, lv.EVENT.PRESSED, *self._panel(240, 180))

        self.activity.on_touch_finger(
            0, lv.EVENT.PRESSING, *self._panel(40, 100))
        self.assertTrue(self.activity.holds.is_held(doom.KEY_LEFT))
        self.assertTrue(self.activity.holds.is_held(doom.KEY_FIRE))

        self.activity.on_touch_finger(
            0, lv.EVENT.RELEASED, *self._panel(40, 100))
        self.assertFalse(self.activity.holds.is_held(doom.KEY_LEFT))
        self.assertTrue(self.activity.holds.is_held(doom.KEY_FIRE))

        self.activity.on_touch_finger(
            1, lv.EVENT.RELEASED, *self._panel(240, 180))
        self.assertEqual(self.activity.holds.held(), {})

    def test_the_use_band_holds_use(self):
        self._touch_game(lv.EVENT.PRESSED, 240, 90)
        self.assertEqual(self.engine.keys, [(doom.KEY_USE, True)])
        self.assertIn(doom.KEY_USE, self.activity.holds.held())

    def test_the_menu_band_taps_escape(self):
        self._touch_game(lv.EVENT.PRESSED, 240, 20)
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ESCAPE, True), (doom.KEY_ESCAPE, False),
        ])

    # -- menus -------------------------------------------------------------

    def _menu_open(self):
        self.engine.menu = True
        self.engine.keys = []

    def test_the_menu_uses_the_tuned_scroll_step(self):
        self.assertEqual(doom.MENU_SWIPE_STEP, 32)
        self.assertEqual(self.activity._menu_swipe.step,
                         doom.MENU_SWIPE_STEP)

    def test_a_menu_tap_activates_the_row_under_the_finger(self):
        self._menu_open()
        self._touch_game(lv.EVENT.PRESSED, 110, 70)
        self._touch_game(lv.EVENT.RELEASED, 110, 70)
        self.assertEqual(self.engine.menu_taps, [(110, 70)])
        # Nothing was fired, used, or turned: the tap belongs to the menu.
        self.assertEqual(self.engine.keys, [])

    def test_a_menu_drag_scrolls_by_travel_and_does_not_tap(self):
        self._menu_open()
        self._touch_game(lv.EVENT.PRESSED, 80, 100)
        self._touch_game(lv.EVENT.PRESSING, 80, 60)
        self._touch_game(lv.EVENT.PRESSING, 80, 20)
        self._touch_game(lv.EVENT.RELEASED, 80, 20)
        self.assertEqual(self.engine.menu_scrolls, [-1, -1])
        self.assertEqual(self.engine.menu_taps, [])

    def test_a_quick_menu_swipe_still_moves_one_row(self):
        # The frame loop may see only PRESSED and RELEASED: the release point
        # is where the finger went, so it still scrolls. The default step is
        # 32 logical px, so the quick swipe has to travel that far.
        self._menu_open()
        self._touch_game(lv.EVENT.PRESSED, 80, 100)
        self._touch_game(lv.EVENT.RELEASED, 80, 68)
        self.assertEqual(self.engine.menu_scrolls, [-1])
        self.assertEqual(self.engine.menu_taps, [])

    def test_a_menu_drag_can_reverse_and_stop(self):
        self._menu_open()
        self._touch_game(lv.EVENT.PRESSED, 80, 100)
        self._touch_game(lv.EVENT.PRESSING, 80, 68)
        self._touch_game(lv.EVENT.PRESSING, 80, 100)
        # Holding still adds nothing, and lifting stops the list.
        self._touch_game(lv.EVENT.PRESSING, 80, 100)
        self.assertEqual(self.engine.menu_scrolls, [-1, 1])
        self._touch_game(lv.EVENT.RELEASED, 80, 100)
        self.assertEqual(self.engine.menu_scrolls, [-1, 1])
        self.assertEqual(self.engine.menu_taps, [])

    def test_the_button_side_confirms_in_a_menu(self):
        self._menu_open()
        self._touch_game(lv.EVENT.PRESSED, 240, 90)
        self._touch_game(lv.EVENT.RELEASED, 240, 90)
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ENTER, True), (doom.KEY_ENTER, False)])
        self.assertEqual(self.engine.menu_taps, [])

    def test_the_menu_band_still_toggles_an_open_menu(self):
        # The top of the button side is the menu/back control, not confirm:
        # otherwise a menu could only be closed from a keyboard.
        self._menu_open()
        self._touch_game(lv.EVENT.PRESSED, 240, 20)
        self._touch_game(lv.EVENT.RELEASED, 240, 20)
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ESCAPE, True), (doom.KEY_ESCAPE, False)])
        self.assertEqual(self.engine.menu_taps, [])

    def test_a_save_slot_tap_goes_to_the_engine_with_its_point(self):
        self._menu_open()
        # Save/load rows sit under the main menu area, 16 px apart.
        self._touch_game(lv.EVENT.PRESSED, 100, 62)
        self._touch_game(lv.EVENT.RELEASED, 100, 62)
        self._touch_game(lv.EVENT.PRESSED, 100, 142)
        self._touch_game(lv.EVENT.RELEASED, 100, 142)
        self.assertEqual(self.engine.menu_taps, [(100, 62), (100, 142)])

    def test_only_one_finger_drives_an_open_menu(self):
        self._menu_open()
        self._touch_game(lv.EVENT.PRESSED, 80, 100)
        self.activity.on_touch_finger(
            1, lv.EVENT.PRESSED, *self._panel(80, 120))
        self.activity.on_touch_finger(
            1, lv.EVENT.PRESSING, *self._panel(80, 40))
        self.assertEqual(self.engine.menu_scrolls, [])
        self._touch_game(lv.EVENT.RELEASED, 80, 100)
        self.assertEqual(self.engine.menu_taps, [(80, 100)])

    def test_a_thumb_that_was_walking_keeps_its_zone_in_a_menu(self):
        # The menu can open under a held thumb (Y with the other hand); the
        # held thumb must not start driving the list.
        self._touch_game(lv.EVENT.PRESSED, 80, 100)
        self._menu_open()
        self._touch_game(lv.EVENT.PRESSING, 40, 100)
        self.assertTrue(self.activity.holds.is_held(doom.KEY_LEFT))
        self.assertEqual(self.engine.menu_scrolls, [])
        self._touch_game(lv.EVENT.RELEASED, 40, 100)
        self.assertEqual(self.engine.menu_taps, [])

    def test_the_menu_timer_polls_between_frames(self):
        # A quick swipe can live in the driver's cache for less than one frame.
        # The menu timer reads the same cache between frames, and the frame
        # loop then leaves the panel alone so nothing is seen twice.
        class _Touch:
            available = True

            def __init__(self):
                self.polls = 0

            def poll(self):
                self.polls += 1
                return []

        touch = _Touch()
        self.activity.touch = touch
        self._menu_open()
        self.activity._menu_input()
        self.assertEqual(touch.polls, 1)
        # The frame loop must not read the same report again.
        self.activity._poll_touch()
        self.assertEqual(touch.polls, 1)

        # With the menu closed the timer is idle and the frame loop is back.
        self.engine.menu = False
        self.activity._menu_input()
        self.assertEqual(touch.polls, 1)
        self.activity._poll_touch()
        self.assertEqual(touch.polls, 2)

    def test_a_menu_timer_poll_routes_its_events_through_the_menu(self):
        class _Touch:
            available = True

            def __init__(self, events):
                self.events = events

            def poll(self):
                return list(self.events)

        x, y = self._panel(110, 70)
        self.activity.touch = _Touch([
            (0, "pressed", x, y), (0, "released", x, y)])
        self._menu_open()
        self.activity._menu_input()
        self.assertEqual(self.engine.menu_taps, [(110, 70)])

    def test_a_thumb_at_the_panel_bottom_is_the_button_side(self):
        # The rotation guard: the panel's bottom edge is Doom's *right*, so it
        # must land in a button band, not on the joystick.
        x = self.activity._surface._image_x + 100
        self._touch(lv.EVENT.PRESSED, x, SURFACE_HEIGHT - 10)
        self.assertEqual(self.activity.zones.zone(), "use")

    def test_a_thumb_at_the_panel_top_is_the_joystick(self):
        x = self.activity._surface._image_x + 100
        self._touch(lv.EVENT.PRESSED, x, 10)
        self.assertEqual(self.activity.zones.zone(), "stick")
        self.assertEqual(self.engine.keys, [])

    # -- lifecycle --------------------------------------------------------

    def test_pausing_releases_held_keys_and_ends_the_surface(self):
        self._on_key_press()
        self.activity.onPause(None)

        self.assertEqual(self.engine.keys[-1], (doom.KEY_RIGHT, False))
        self.assertEqual(self.activity.holds.held(), {})
        self.assertEqual(self.engine.pauses, 1)
        self.assertFalse(self.activity._surface._active)

    def test_resuming_starts_the_engine_again_but_not_the_core(self):
        self.activity.onPause(None)
        self.activity.onResume(None)
        self.assertEqual(self.engine.resumes, 1)
        self.assertEqual(len(self.engine.started), 0, "the engine restarted")
        self.assertTrue(self.activity._surface._active)

    def test_the_engine_can_ask_the_app_to_close(self):
        closed = []
        self.activity.finish = lambda: closed.append(True)
        self.engine.quit = True
        self.activity._next_frame_ms = 0
        self.activity._drawframe()

        self.assertEqual(closed, [True], "the activity did not finish")
        self.assertTrue(self.activity._paused)
        # Idempotent: a second frame cannot finish it twice.
        self.activity._drawframe()
        self.assertEqual(closed, [True])

    def test_stopping_hands_the_engine_back(self):
        self.activity.onStop(None)
        self.assertEqual(self.engine.stops, 1)
        self.assertIsNone(self.activity.engine)
        self.assertFalse(self.activity._started)

    def _on_key_press(self):
        self.activity.on_key_event(lv.KEY.RIGHT)
        self.assertIn(doom.KEY_RIGHT, self.activity.holds.held())

    # -- stats ------------------------------------------------------------

    def test_stats_count_the_keys_the_engine_took(self):
        self.activity.holds.tap(doom.KEY_ESCAPE)
        self.assertEqual(self.engine.keys, [
            (doom.KEY_ESCAPE, True), (doom.KEY_ESCAPE, False)])
        self.assertEqual(self.activity.get_stats()["keys"], 2)
        self.assertEqual(self.activity.get_stats()["engine"], "fake")


class TestDoomOnTheRealApp(unittest.TestCase):

    def setUp(self):
        if natmod is None:
            # These drive the native module itself (its key constants and
            # blit_band); on a badge the app runs the flash-resident core.
            self.skipTest("no native module for this host")
        self.wad = _find_wad()
        if self.wad is None:
            self.skipTest("no WAD installed (put one at doom1.wad)")
        self.assertTrue(AppManager.start_app("com.micropythonos.doom"))
        _wait_ms(1500)
        self.activity = None
        for entry in screen_stack:
            if type(entry[0]).__name__ == "Doom":
                self.activity = entry[0]
        self.assertIsNotNone(self.activity, "the Doom activity is not on the stack")

    def tearDown(self):
        while len(screen_stack) > 1:
            remove_and_stop_current_activity()

    def test_the_demo_renders_into_the_surface(self):
        stats = self.activity.get_stats()
        self.assertEqual(stats["wad"], absolute(self.wad))
        self.assertEqual(stats["engine"], "natmod")
        self.assertTrue(stats["frames"] > 0, "no frames were presented")
        surface = self.activity._surface
        # Doom's demo draws a level: the surface must not be one flat colour.
        colours = set()
        for i in range(0, len(surface.buffer), 997):
            colours.add(surface.buffer[i])
            if len(colours) > 4:
                break
        self.assertTrue(len(colours) > 4, "the surface looks blank")

    def _press(self, code, wait=350):
        self.activity.holds.tap(code)
        _wait_ms(wait)

    def _start_a_game(self):
        # From the attract demo: main menu, New Game, episode, skill.
        for code in (natmod.KEY_ESCAPE, natmod.KEY_ENTER,
                     natmod.KEY_ENTER, natmod.KEY_ENTER):
            self._press(code)
        _wait_ms(800)

    def test_a_save_is_written_overwritten_and_loaded_again(self):
        # The save paths live in the engine's own storage. They used to be
        # blocks the collector only knew about through C globals, so a
        # collection before the slot list was drawn could free them.
        import gc

        save_dir = doom.prefs_dir() + "/.savegame"
        slot = save_dir + "/doomsav0.dsg"
        for path in (slot,):
            try:
                os.remove(path)
            except OSError:
                pass

        self._start_a_game()
        gc.collect()

        # F2 is Doom's own "save game" key.
        self._press(0xBC, 500)          # Save Game
        self._press(natmod.KEY_ENTER)   # the first slot
        self._press(natmod.KEY_ENTER)   # confirm the name
        _wait_ms(1500)
        self.assertTrue(os.path.exists(slot), "the save slot was not written")
        handle = open(slot, "rb")
        try:
            first = handle.read()
        finally:
            handle.close()
        self.assertTrue(len(first) > 1000, "the save file is short")

        # Saving over the occupied slot removes the old file and renames a
        # new temporary one into place: both must work, and the level clock
        # makes the second file different.
        self._press(0xBC, 500)
        self._press(natmod.KEY_ENTER)
        self._press(natmod.KEY_ENTER)
        _wait_ms(1500)
        handle = open(slot, "rb")
        try:
            second = handle.read()
        finally:
            handle.close()
        self.assertFalse(first == second, "the save was not replaced")

        # Relaunch and load the slot back. The list is read from disk, which
        # is where the freed save directory used to be dereferenced.
        while len(screen_stack) > 1:
            remove_and_stop_current_activity()
        self.assertTrue(AppManager.start_app("com.micropythonos.doom"))
        _wait_ms(1500)
        for entry in screen_stack:
            if type(entry[0]).__name__ == "Doom":
                self.activity = entry[0]
        self.assertIsNotNone(self.activity)
        _wait_ms(700)
        self._press(natmod.KEY_ESCAPE, 500)   # the main menu
        self._press(natmod.KEY_DOWN)          # Options
        self._press(natmod.KEY_DOWN)          # Load Game
        self._press(natmod.KEY_ENTER, 500)    # the slot list
        self._press(natmod.KEY_ENTER, 500)    # the first slot

        frames = self.activity.get_stats()["frames"]
        _wait_ms(800)
        self.assertTrue(self.activity.get_stats()["frames"] > frames,
                        "the game stopped after loading a save")
        self.assertFalse(self.activity.engine.quit,
                         "loading a save asked to close the game")

    def test_pausing_stops_the_frame_loop(self):
        self.activity.onPause(None)
        frames = self.activity.get_stats()["frames"]
        _wait_ms(300)
        self.assertEqual(self.activity.get_stats()["frames"], frames)
        self.activity.onResume(None)
        _wait_ms(300)
        self.assertTrue(self.activity.get_stats()["frames"] > frames,
                        "resuming did not restart the loop")

    def test_quitting_from_dooms_menu_leaves_the_app(self):
        # Doom's quit used to free its framebuffer under the running frame
        # loop; the engine asks the host to close the activity instead.
        for code in (natmod.KEY_ESCAPE, natmod.KEY_DOWN, natmod.KEY_DOWN,
                     natmod.KEY_DOWN, natmod.KEY_DOWN, natmod.KEY_DOWN):
            self.activity.holds.tap(code)
            _wait_ms(350)
        self.activity.holds.tap(natmod.KEY_ENTER)
        _wait_ms(1500)
        names = [type(entry[0]).__name__ for entry in screen_stack]
        self.assertEqual("Doom" in names, False,
                         "the app is still on the stack after quitting")

    def test_a_band_blit_writes_that_band_only(self):
        surface = self.activity._surface
        surface.buffer[:] = bytes(len(surface.buffer))
        natmod.blit_band(surface.buffer, 1, surface.rows_per_band)
        rows = surface.rows_per_band
        band_start = rows * surface.width * 2
        band_end = band_start + rows * surface.width * 2
        self.assertEqual(surface.buffer[:band_start], bytes(band_start),
                         "rows above the band were written")
        self.assertNotEqual(surface.buffer[band_start:band_end],
                            bytes(band_end - band_start),
                            "the band was not drawn")


class TestDoomOnTheRealDisplay(unittest.TestCase):

    def test_the_surface_is_letterboxed_on_the_panel(self):
        if mpos.ui.main_display is None:
            self.skipTest("no display")
        display = mpos.ui.main_display
        if (display.get_horizontal_resolution() < doom.GAME_WIDTH
                or display.get_vertical_resolution() < doom.GAME_HEIGHT):
            # A display narrower than Doom's landscape frame gets the picture
            # rotated into a 200x320 surface instead (see surface_size).
            self.skipTest("panel is smaller than Doom's landscape frame")
        screen = lv.obj()
        lv.screen_load(screen)
        try:
            from mpos.ui.native_display import NativeDisplay
            surface = NativeDisplay(screen, width=doom.GAME_WIDTH,
                                    height=doom.GAME_HEIGHT)
        finally:
            lv.screen_load(lv.obj())
        self.assertEqual(surface.width, doom.GAME_WIDTH)
        self.assertEqual(surface.height, doom.GAME_HEIGHT)
        if surface.display.get_vertical_resolution() > doom.GAME_HEIGHT:
            self.assertTrue(surface._image_y > 0, "the surface is not centred")


class TestDoomCoreLog(unittest.TestCase):
    """The core's log callback writes to the RAM log, not to the UART."""

    class _Capture(logging.Handler):
        def __init__(self):
            logging.Handler.__init__(self)
            self.records = []

        def emit(self, record):
            # MicroPython's logging reuses one LogRecord, so copy the values.
            self.records.append((record.levelno, record.message))

    def setUp(self):
        self.capture = self._Capture()
        doom.logger.addHandler(self.capture)
        self.saved_level = doom.logger.level
        doom.logger.setLevel(logging.INFO)

    def tearDown(self):
        doom.logger.handlers.remove(self.capture)
        doom.logger.setLevel(self.saved_level)

    def test_a_profile_line_is_info_with_the_apps_prefix(self):
        doom._CoreEngine._log(
            "core: engine 15.2 ms, convert 4.1 ms, present 21.0 ms (gs 4 menu 0)")
        self.assertEqual(
            self.capture.records,
            [(logging.INFO,
              "doom: core: engine 15.2 ms, convert 4.1 ms, present 21.0 ms "
              "(gs 4 menu 0)")])


if __name__ == "__main__":
    unittest.main()
