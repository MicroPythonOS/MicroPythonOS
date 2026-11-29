"""Desktop Duke3D: the native module booted for real, plus save/load.

The badge runs the same engine as a flash-resident core and is not what these
tests exercise; the desktop path was added because there is no MMU window to
map a core into. Booting the module with the bundled compacted GRP is a few
seconds of C work, so this test runs a short session, checks that bands reach
the surface, and round-trips the engine's own save/load functions through the
app's prefs directory.

The engine needs ``module_x64.mpy`` in the app directory and the bundled
``*.grp.zip``; both are released with the app, so a checkout with the app
installed runs this. A host without the native module skips.
"""

import os
import sys
import time
import unittest

import lvgl as lv  # noqa: F401 - the graphical test runner boots LVGL

import mpos.ui  # noqa: F401

APP_DIR = "apps/com.micropythonos.duke3d"
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)

from mpos.ui.native_assets import absolute, free_asset_buffer  # noqa: E402

try:
    import duke3d  # noqa: E402
except ImportError:  # the app is not installed on this checkout/device
    duke3d = None

try:
    from mpos import zipasset  # noqa: F401
except ImportError:
    zipasset = None

try:
    import module_x64  # noqa: F401
except Exception:  # noqa: BLE001 - no native module for this host/arch
    module_x64 = None


class _FakeDisplay:
    def __init__(self, width, height):
        self._width = width
        self._height = height

    def get_horizontal_resolution(self):
        return self._width

    def get_vertical_resolution(self):
        return self._height


class _FakeSurface:
    """Records bands instead of drawing: the engine's frame path without LVGL."""

    def __init__(self, width, height, rows):
        self.width = width
        self.height = height
        self.rows_per_band = rows
        self.band_count = (height + rows - 1) // rows
        self.buffer = bytearray(width * height * 2)
        self._active = True
        self.invalidated = []
        self.flushed = 0

    def invalidate_band(self, band):
        self.invalidated.append(band)

    def flush(self):
        self.flushed += 1
        return True


class TestDuke3DDesktop(unittest.TestCase):

    def setUp(self):
        if duke3d is None:
            self.skipTest("the Duke3D app is not installed")
        if sys.platform == "darwin":
            self.skipTest("the desktop engine needs a low mapping macOS lacks")
        self.prefs = absolute("prefs/" + duke3d.APP_NAME)
        self.save = self.prefs + "/duke3d/game0.sav"
        try:
            os.remove(self.save)
        except OSError:
            pass

    def tearDown(self):
        try:
            os.remove(self.save)
        except OSError:
            pass

    def test_desktop_selects_the_native_module(self):
        if sys.platform == "esp32":
            self.skipTest("the badge runs the flash-resident core")
        if module_x64 is None:
            self.skipTest("no native Duke3D module for this host")
        engine = duke3d._NatmodEngine()
        self.assertIsInstance(engine, duke3d._NatmodEngine)
        self.assertEqual(engine.surface_size(_FakeDisplay(320, 240)),
                         (duke3d.GAME_WIDTH, duke3d.GAME_HEIGHT))

    def test_the_engine_draws_and_saves(self):
        if sys.platform == "esp32":
            self.skipTest("the badge runs the flash-resident core")
        if module_x64 is None:
            self.skipTest("no native Duke3D module for this host")
        if zipasset is None:
            self.skipTest("this firmware has no zipasset support")

        loading = lambda text, done=0, total=0: None
        grp = duke3d.prepare_grp(loading)
        engine = duke3d._NatmodEngine()
        surface = _FakeSurface(duke3d.GAME_WIDTH, duke3d.GAME_HEIGHT,
                               rows=72)
        try:
            engine.start(grp, surface)
            now = time.ticks_ms()
            for _ in range(10):
                now = time.ticks_add(now, 20)
                engine.tick(now)
            # A launch lands on the title menu, as the game does; go into a
            # level before measuring the frame path or saving (a save from
            # the menu has no level to thumbnail and is not a real flow).
            engine._duke.debug_newgame()
            for _ in range(110):
                now = time.ticks_add(now, 20)
                engine.tick(now)
            mode = engine._duke.debug_mode()
            self.assertEqual(mode[0] & 4, 4,
                             "no level is running: %r" % (mode,))
            self.assertFalse(engine.quit, "the engine asked to quit")
            self.assertTrue(surface.invalidated,
                            "no band reached the surface")
            self.assertTrue(surface.flushed, "no band was flushed")

            self.assertEqual(engine._duke.save_slot(0), 0)
            self.assertTrue(os.stat(self.save)[6] > 0,
                            "save file is empty")
            self.assertEqual(engine._duke.load_slot(0), 0)
        finally:
            engine.stop()
            buffer, _size = grp
            if not isinstance(buffer, str):
                free_asset_buffer(buffer)

    def test_the_engine_mixes_sound(self):
        """Firing the pistol has to reach audio_mix() as real samples.

        The badge's engine task is what mixes, and the host only drains a ring.
        On the desktop the same split runs on one thread. This is the cheapest
        end-to-end check of the path: audiolib decodes the GRP's 2-bit IMA
        ADPCM sample, the mixer runs it into the ring, and the drain returns
        non-silence with the completion callback wired up.
        """
        if sys.platform == "esp32":
            self.skipTest("the badge runs the flash-resident core")
        if module_x64 is None:
            self.skipTest("no native Duke3D module for this host")
        if zipasset is None:
            self.skipTest("this firmware has no zipasset support")

        loading = lambda text, done=0, total=0: None
        grp = duke3d.prepare_grp(loading)
        engine = duke3d._NatmodEngine()
        surface = _FakeSurface(duke3d.GAME_WIDTH, duke3d.GAME_HEIGHT,
                               rows=72)
        pcm = bytearray(1024 * 2)
        try:
            engine.start(grp, surface)
            now = time.ticks_ms()
            # The first drain is what tells the engine a host wants audio;
            # before it, FX_VoiceAvailable() refuses every sound (a board with
            # no PCM output must cost nothing).
            engine.audio_mix(pcm)
            for _ in range(10):
                now = time.ticks_add(now, 20)
                engine.tick(now)
            engine._duke.debug_newgame()
            for _ in range(20):
                now = time.ticks_add(now, 20)
                engine.tick(now)
            engine.key(duke3d.KEY_FIRE, True)
            energy = 0
            samples = 0
            for _ in range(40):
                now = time.ticks_add(now, 25)
                engine.tick(now)
                engine.key(duke3d.KEY_FIRE, False)
                view = memoryview(pcm)[:441 * 2]  # 40 ms at 11025 Hz
                engine.audio_mix(view)
                for i in range(441):
                    value = pcm[i * 2] | (pcm[i * 2 + 1] << 8)
                    if value >= 0x8000:
                        value -= 0x10000
                    energy += value * value
                    samples += 1
            self.assertTrue(samples)
            rms = (energy / samples) ** 0.5
            self.assertTrue(rms > 100.0,
                            "the pistol reached the mixer as silence "
                            "(rms %.1f)" % rms)
        finally:
            engine.stop()
            buffer, _size = grp
            if not isinstance(buffer, str):
                free_asset_buffer(buffer)

    def test_the_engine_plays_music(self):
        """The level's MIDI song has to reach audio_mix() through the OPL player.

        The level asks for its song while it loads, before the host has pulled
        audio; the engine holds the request until the first drain and then
        starts it on the engine task. The effects are muted for the measurement
        so an ambience cannot pass for the song, and the default MusicVolume is
        left alone: the OPL player's own default is silence until the engine's
        volume reaches it.
        """
        if sys.platform == "esp32":
            self.skipTest("the badge runs the flash-resident core")
        if module_x64 is None:
            self.skipTest("no native Duke3D module for this host")
        if zipasset is None:
            self.skipTest("this firmware has no zipasset support")

        loading = lambda text, done=0, total=0: None
        grp = duke3d.prepare_grp(loading)
        engine = duke3d._NatmodEngine()
        surface = _FakeSurface(duke3d.GAME_WIDTH, duke3d.GAME_HEIGHT,
                               rows=72)
        pcm = bytearray(441 * 2)
        try:
            engine.start(grp, surface)
            # A board with no sink never drains, so no song may start.
            self.assertFalse(module_x64.music_playing(),
                             "a song started before the first drain")
            engine.audio_mix(pcm)
            now = time.ticks_ms()

            def frames(count):
                nonlocal now
                energies = []
                for _ in range(count):
                    now = time.ticks_add(now, 25)
                    engine.tick(now)
                    view = memoryview(pcm)[:441 * 2]
                    engine.audio_mix(view)
                    energy = 0
                    for i in range(441):
                        value = pcm[i * 2] | (pcm[i * 2 + 1] << 8)
                        if value >= 0x8000:
                            value -= 0x10000
                        energy += value * value
                    energies.append((energy / 441) ** 0.5)
                return energies

            frames(10)  # let the title menu settle
            engine._duke.debug_newgame()
            frames(80)  # the level and the deferred song start
            self.assertTrue(module_x64.music_playing(),
                            "the level's song never started")
            module_x64.set_fx_volume(0)  # only the OPL output is left
            levels = frames(80)
            loud = 0
            for level in levels:
                if level > 50.0:
                    loud += 1
            self.assertTrue(loud > len(levels) // 2,
                            "the song reached the drain as silence "
                            "(%d of %d loud windows)" % (loud, len(levels)))
        finally:
            engine.stop()
            buffer, _size = grp
            if not isinstance(buffer, str):
                free_asset_buffer(buffer)

    def test_the_jump_key_leaves_the_floor(self):
        """B is the pad's jump and the engine's own jump binding (A)."""
        if sys.platform == "esp32":
            self.skipTest("the badge runs the flash-resident core")
        if module_x64 is None:
            self.skipTest("no native Duke3D module for this host")
        if zipasset is None:
            self.skipTest("this firmware has no zipasset support")

        loading = lambda text, done=0, total=0: None
        grp = duke3d.prepare_grp(loading)
        engine = duke3d._NatmodEngine()
        surface = _FakeSurface(duke3d.GAME_WIDTH, duke3d.GAME_HEIGHT,
                               rows=72)
        try:
            engine.start(grp, surface)
            now = time.ticks_ms()
            for _ in range(10):
                now = time.ticks_add(now, 20)
                engine.tick(now)
            engine._duke.debug_newgame()
            for _ in range(60):
                now = time.ticks_add(now, 20)
                engine.tick(now)
            floor = module_x64.pos()[9]

            engine.key(duke3d.KEY_JUMP, True)
            peak = floor
            for _ in range(25):  # the key edge, then ~0.5 s of flight
                now = time.ticks_add(now, 20)
                engine.tick(now)
                height = module_x64.pos()[9]
                if height < peak:
                    peak = height
            engine.key(duke3d.KEY_JUMP, False)
            # z grows downward, so airborne is a smaller z.
            self.assertTrue(peak < floor - 2000,
                            "jump moved the player %d units" % (floor - peak))
        finally:
            engine.stop()
            buffer, _size = grp
            if not isinstance(buffer, str):
                free_asset_buffer(buffer)

    def test_a_held_key_does_not_run_at_render_speed(self):
        """A held direction must advance the game at the engine's tic rate.

        The native module's clock is the host's, and the engine installs its
        timer during start-up. When start-up saw a zero clock, the first tick
        looked like the whole host uptime had elapsed: ``totalclock`` jumped
        far ahead of the engine's own ``ototalclock``, and every
        ``faketimerhandler()`` call inside the renderer then counted as a game
        tic, so one short press ran the player across the level.
        """
        if sys.platform == "esp32":
            self.skipTest("the badge runs the flash-resident core")
        if module_x64 is None:
            self.skipTest("no native Duke3D module for this host")
        if zipasset is None:
            self.skipTest("this firmware has no zipasset support")

        loading = lambda text, done=0, total=0: None
        grp = duke3d.prepare_grp(loading)
        engine = duke3d._NatmodEngine()
        surface = _FakeSurface(duke3d.GAME_WIDTH, duke3d.GAME_HEIGHT,
                               rows=72)
        # A host that has been up for days is where the runaway clock showed:
        # the first tick must continue from the clock start() was given, not
        # from zero.
        started_at = 900000000
        try:
            engine.start(grp, surface, now_ms=started_at)
            now = started_at
            for _ in range(10):
                now = time.ticks_add(now, 20)
                engine.tick(now)
            engine._duke.debug_newgame()
            for _ in range(60):
                now = time.ticks_add(now, 20)
                engine.tick(now)

            # pos() = (x, y, ang, totalclock, sector, ototalclock, fifo,
            #          key_down, velocity, z)
            start = module_x64.pos()
            self.assertTrue(start[3] - start[5] < 100,
                            "the engine clock ran away from its tic clock")
            self.assertTrue(start[3] < 1000,
                            "the engine clock did not start with the session")

            engine.key(duke3d.KEY_UP, True)
            for _ in range(50):  # one second of engine time
                now = time.ticks_add(now, 20)
                engine.tick(now)
            engine.key(duke3d.KEY_UP, False)
            for _ in range(25):
                now = time.ticks_add(now, 20)
                engine.tick(now)

            end = module_x64.pos()
            dx = end[0] - start[0]
            dy = end[1] - start[1]
            walked = int((dx * dx + dy * dy) ** 0.5)
            # A second of walking covers a few tiles; the runaway clock covered
            # the room in the first frame. The bound is loose on purpose: the
            # level and the spawn sector are the bundled episode's, not this
            # test's.
            self.assertTrue(walked < 6000,
                            "one second of holding a direction moved %d units"
                            % walked)
            self.assertTrue(end[3] - end[5] < 100,
                            "the engine clock ran away from its tic clock")
            self.assertEqual(end[7], 0, "the key is still down after release")
        finally:
            engine.stop()
            buffer, _size = grp
            if not isinstance(buffer, str):
                free_asset_buffer(buffer)
