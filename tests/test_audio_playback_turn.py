"""While a clip plays, an LVGL pass gives the player thread its turn and waits
while it prepares audio, but never for long and never while it is paused."""

import sys
import time
import unittest

import mpos.audio.audiomanager as audiomanager
import mpos.audio.playback_turn as turn
from mpos.audio.stream_mp3 import MP3Stream
from mpos.audio.stream_wav import WAVStream


class _TurnTest(unittest.TestCase):

    def setUp(self):
        turn._players = 0
        turn.idle()

    def tearDown(self):
        turn._players = 0
        turn.idle()

    def _redraws(self):
        return turn.on_task_handler(1, None) is not False


class TestTurn(_TurnTest):

    def test_redraws_when_nothing_plays(self):
        self.assertTrue(self._redraws())
        turn.preparing()  # a late call after the player ended changes nothing
        self.assertTrue(self._redraws())

    def test_a_starting_player_goes_first(self):
        turn.begin()
        self.assertFalse(self._redraws())

    def test_redraws_while_the_player_waits_for_the_output(self):
        turn.begin()
        turn.idle()
        self.assertTrue(self._redraws())
        turn.preparing()
        self.assertFalse(self._redraws())

    def test_redraws_again_when_the_player_ends(self):
        turn.begin()
        turn.end()
        self.assertTrue(self._redraws())
        turn.end()  # never below zero
        turn.begin()
        self.assertFalse(self._redraws())

    def test_a_slow_player_cannot_freeze_the_screen(self):
        turn.begin()
        turn._since = time.ticks_add(time.ticks_ms(), -turn.HOLD_MS)
        self.assertTrue(self._redraws())

    def test_gives_a_waiting_thread_the_gil_only_while_a_clip_plays(self):
        sleeps = []

        class _Time:
            ticks_ms = staticmethod(time.ticks_ms)
            ticks_diff = staticmethod(time.ticks_diff)
            sleep_ms = staticmethod(sleeps.append)

        old, turn.time = turn.time, _Time
        try:
            turn.on_task_handler(1, None)
            self.assertEqual(sleeps, [])
            turn.begin()
            turn.on_task_handler(1, None)
            self.assertTrue(sleeps)
            self.assertTrue(all(value == 0 for value in sleeps))
        finally:
            turn.time = old

    def test_only_installed_on_esp32(self):
        added = []

        class _TaskHandler:
            def add_event_cb(self, callback, event):
                added.append((callback, event))

        class _Sys:
            platform = "esp32"

        old = turn.sys
        try:
            for platform, expected in (("esp32", [(turn.on_task_handler, 1)]), ("darwin", [])):
                _Sys.platform = platform
                turn.sys = _Sys
                del added[:]
                turn.install(_TaskHandler(), 1)
                self.assertEqual(added, expected)
        finally:
            turn.sys = old


class _Output:
    """An I2S output that notes whether a redraw could run during each write."""

    def __init__(self, test, results):
        self.test = test
        self.results = results
        self.redraws = []

    def write(self, buf):
        self.redraws.append(self.test._redraws())
        return self.results.pop(0) if self.results else len(buf)


class TestPlayer(_TurnTest):

    def test_a_write_lets_the_screen_redraw_and_then_it_is_the_players_turn(self):
        turn.begin()
        for stream_class in (WAVStream, MP3Stream):
            stream = stream_class("x", 0, 100, {}, None)
            stream._i2s = _Output(self, [4, 0, None])  # partly, nothing, all the rest
            stream._write_i2s(memoryview(bytearray(10)))
            self.assertEqual(stream._i2s.redraws, [True, True, True])
            self.assertFalse(self._redraws())

    def _start(self, start_new_thread):
        class _Thread:
            stack_size = staticmethod(lambda size: 0)

        _Thread.start_new_thread = staticmethod(start_new_thread)
        manager = audiomanager.AudioManager.get()
        output = audiomanager.AudioManager.Output(name="t", kind="i2s", i2s_pins={"sck": 1, "ws": 2, "sd": 3})
        player = audiomanager.Player(manager, file_path="x.wav", output=output, sample_rate=44100)
        old = audiomanager._thread
        audiomanager._thread = _Thread
        try:
            manager._determine_player_rate, rate = lambda p: 44100, manager._determine_player_rate
            player.start()
        finally:
            audiomanager._thread = old
            manager._determine_player_rate = rate
            manager._session_finished(player)
        return player

    def test_the_turn_ends_with_the_thread_even_if_playing_fails(self):
        started = []
        player = self._start(lambda f, args: started.append(f))
        self.assertFalse(self._redraws())

        def fails():
            raise ValueError("no such file")

        player._play_wav = fails
        with self.assertRaises(ValueError):
            started[0]()
        self.assertEqual(turn._players, 0)
        self.assertTrue(self._redraws())

    def test_no_turn_is_left_when_the_thread_does_not_start(self):
        def no_memory(f, args):
            raise OSError("can't create thread")

        with self.assertRaises(OSError):
            self._start(no_memory)
        self.assertEqual(turn._players, 0)


class TestPause(_TurnTest):

    PATH = "/tmp/test_audio_playback_turn.wav"

    def test_a_paused_clip_does_not_hold_back_the_screen(self):
        import struct
        with open(self.PATH, "wb") as f:
            f.write(b"RIFF" + struct.pack("<I", 136) + b"WAVEfmt ")
            f.write(struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16))
            f.write(b"data" + struct.pack("<I", 100) + bytearray(100))
        import mpos.audio.stream_wav as stream_wav
        seen = []
        stream = WAVStream(self.PATH, 0, 100, {}, None)
        stream.force_pcm = True
        stream._open_or_reuse_i2s = lambda *args: setattr(stream, "_i2s", _Output(self, []))
        stream._teardown_i2s = lambda: None
        stream.pause()

        class _Time:
            ticks_ms = staticmethod(time.ticks_ms)
            ticks_diff = staticmethod(time.ticks_diff)

            @staticmethod
            def sleep_ms(ms):
                if stream.is_paused():
                    seen.append(self._redraws())
                    stream.resume()

        old, stream_wav.time = stream_wav.time, _Time
        try:
            turn.begin()
            self.assertFalse(self._redraws())
            stream.play()
        finally:
            stream_wav.time = old
        self.assertEqual(seen, [True])
        self.assertTrue(self._redraws())  # only waits for the end of the clip now


if __name__ == "__main__":
    unittest.main()
