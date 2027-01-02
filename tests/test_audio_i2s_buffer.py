"""The I2S buffer comes from the small internal RAM, so it has to fit the clip,
and a board that is short of internal RAM has to play with a smaller one.

With Lightning Piggy running, a 3.5" Waveshare board had 38 KB left in the
player thread. The fixed 32 KB buffer did not fit, so its 16 kHz mono sounds
were never heard: "I2S init failed: [Errno 12] ENOMEM".
"""

import struct
import sys
import unittest

import mpos.audio.stream_mp3 as stream_mp3
import mpos.audio.stream_wav as stream_wav
from mpos.audio.stream_mp3 import MP3Stream
from mpos.audio.stream_wav import WAVStream

PINS = {"sck": 1, "ws": 2, "sd": 3}


class _FakeI2S:
    TX = 0
    MONO = 1
    STEREO = 2
    free = 0          # internal RAM the buffer has to fit in
    freed_by_gc = 0   # how much of it only comes back with a gc.collect()
    error = None      # raised instead of opening
    tried = []
    written = 0

    def __init__(self, id, ibuf=None, **kwargs):
        cls = _FakeI2S
        cls.tried.append(ibuf)
        cls.rate = kwargs.get("rate")
        if cls.error:
            raise cls.error
        if ibuf > cls.free:
            raise OSError(12, "ESP_ERR_NO_MEM")
        self.ibuf = ibuf

    def write(self, buf):
        _FakeI2S.written += len(buf)
        return len(buf)

    def shift(self, buf, bits, shift):
        pass

    def deinit(self):
        pass


class _FakePin:
    OUT = 1

    def __init__(self, *args):
        pass


class _FakeMachine:
    I2S = _FakeI2S
    Pin = _FakePin


class _FakeGc:
    collected = 0

    @classmethod
    def collect(cls):
        cls.collected += 1
        _FakeI2S.free += _FakeI2S.freed_by_gc
        _FakeI2S.freed_by_gc = 0


class _FakeDecoder:
    """Stands in for the native MP3 decoder: one block of samples per file."""

    def __init__(self):
        self.left = 0

    def reset(self):
        self.left = 3200

    def finish(self):
        pass

    def decode_into(self, data, out, shift):
        n, self.left = self.left, 0
        return n

    def close(self):
        pass


class _FakeMp3dec:
    Decoder = _FakeDecoder


class _I2STest(unittest.TestCase):

    def setUp(self):
        _FakeI2S.free = 1000000
        _FakeI2S.freed_by_gc = 0
        _FakeI2S.error = None
        _FakeI2S.tried = []
        _FakeI2S.written = 0
        _FakeGc.collected = 0
        self._old = (stream_wav.machine, getattr(stream_wav, "gc", None))
        stream_wav.machine = _FakeMachine
        stream_wav.gc = _FakeGc

    def tearDown(self):
        stream_wav.machine, stream_wav.gc = self._old


class TestBufferSize(unittest.TestCase):

    def test_16_khz_mono_needs_only_8_kib(self):
        self.assertEqual(WAVStream.compute_i2s_buffer_size(16000, 1), 8192)

    def test_44_khz_stereo_keeps_32_kib(self):
        self.assertEqual(WAVStream.compute_i2s_buffer_size(44100, 2), 32768)

    def test_every_format_gets_at_least_as_long_a_buffer_as_44_khz_stereo(self):
        shortest = 32768 * 1000 // (44100 * 4)
        for rate in (8000, 11025, 16000, 22050, 32000, 44100):
            for channels in (1, 2):
                size = WAVStream.compute_i2s_buffer_size(rate, channels)
                ms = size * 1000 // (rate * channels * 2)
                self.assertTrue(ms >= shortest, "%d Hz, %d ch: %d ms" % (rate, channels, ms))
                self.assertTrue(8192 <= size <= 32768)


class TestLowMemory(_I2STest):

    def _open(self, rate, channels):
        stream = WAVStream("x.wav", 0, 100, dict(PINS), None)
        ibuf = WAVStream.compute_i2s_buffer_size(rate, channels)
        stream._open_or_reuse_i2s(rate, channels, ibuf, False)
        return stream

    def test_enough_memory_opens_at_the_first_try(self):
        self.assertEqual(self._open(44100, 2)._i2s.ibuf, 32768)
        self.assertEqual(_FakeI2S.tried, [32768])
        self.assertEqual(_FakeGc.collected, 0)

    def test_garbage_is_collected_before_the_buffer_gets_smaller(self):
        _FakeI2S.free = 10000
        _FakeI2S.freed_by_gc = 30000
        self.assertEqual(self._open(44100, 2)._i2s.ibuf, 32768)
        self.assertEqual(_FakeI2S.tried, [32768, 32768])
        self.assertEqual(_FakeGc.collected, 1)

    def test_short_of_memory_uses_a_smaller_buffer(self):
        _FakeI2S.free = 20000
        self.assertEqual(self._open(44100, 2)._i2s.ibuf, 16384)

    def test_no_room_for_the_smallest_buffer_is_an_error(self):
        _FakeI2S.free = 4000
        with self.assertRaises(OSError):
            self._open(44100, 2)
        self.assertEqual(_FakeI2S.tried[-1], 8192)

    def test_other_errors_are_not_retried(self):
        _FakeI2S.error = OSError(19, "ENODEV")
        with self.assertRaises(OSError):
            self._open(44100, 2)
        self.assertEqual(len(_FakeI2S.tried), 1)

    def test_a_reused_warm_output_keeps_its_real_buffer_size(self):
        _FakeI2S.free = 20000
        first = WAVStream("x.wav", 0, 100, dict(PINS), None)
        second = WAVStream("y.wav", 0, 100, dict(PINS), None)
        try:
            first._open_or_reuse_i2s(44100, 2, 32768, True)
            second._open_or_reuse_i2s(44100, 2, 32768, True)
            self.assertTrue(second._i2s is first._i2s)
            self.assertEqual(second._i2s_ibuf, 16384)
        finally:
            WAVStream._warm = None
            WAVStream._warm_busy = False


class _FakePWM:
    running = 0
    started = 0

    def __init__(self, pin):
        _FakePWM.running += 1
        _FakePWM.started += 1

    def freq(self, value):
        pass

    def duty_u16(self, value):
        pass

    def deinit(self):
        _FakePWM.running -= 1


class TestClockAndCodecAroundARetry(_I2STest):
    """Only I2S is opened again: MCLK and the codec are started once, whether
    on_open runs before I2S (default) or after it (warm output)."""

    def setUp(self):
        super().setUp()
        _FakePWM.running = _FakePWM.started = 0
        self.calls = []
        _FakeMachine.PWM = _FakePWM
        self._old_machine = sys.modules.get("machine")
        sys.modules["machine"] = _FakeMachine

    def tearDown(self):
        WAVStream._warm = None
        WAVStream._warm_busy = False
        if self._old_machine is None:
            del sys.modules["machine"]
        else:
            sys.modules["machine"] = self._old_machine
        super().tearDown()

    def _stream(self):
        pins = dict(PINS)
        pins["mck"] = 12
        return WAVStream("x.wav", 0, 100, pins, None,
                         on_open=lambda: self.calls.append(("open", len(_FakeI2S.tried))),
                         on_close=lambda: self.calls.append(("close", len(_FakeI2S.tried))))

    def test_default_order(self):
        _FakeI2S.free = 10000
        self._stream()._open_or_reuse_i2s(44100, 2, 32768, False)
        self.assertEqual(_FakeI2S.tried, [32768, 32768, 16384, 8192])
        self.assertEqual(self.calls, [("open", 0)])
        self.assertEqual(_FakePWM.started, 1)

    def test_warm_order(self):
        _FakeI2S.free = 10000
        self._stream()._open_or_reuse_i2s(44100, 2, 32768, True)
        self.assertEqual(self.calls, [("open", 4)])
        self.assertEqual(_FakePWM.started, 1)

    def test_the_amplifier_is_told_the_rate_before_it_opens(self):
        _FakeI2S.free = 100000
        for warm in (False, True):
            self.calls = []
            stream = self._stream()
            stream.on_sample_rate = lambda rate: self.calls.append(("rate", rate))
            stream._open_or_reuse_i2s(22050, 1, 8192, warm)
            self.assertEqual([name for name, _ in self.calls], ["rate", "open"])
            self.assertEqual(self.calls[0], ("rate", 22050))
            self.assertEqual(_FakeI2S.rate, 22050)

    def test_the_amplifier_can_change_the_rate(self):
        _FakeI2S.free = 100000
        stream = self._stream()
        stream.on_sample_rate = lambda rate: rate + 9
        stream._open_or_reuse_i2s(22050, 1, 8192, False)
        self.assertEqual(_FakeI2S.rate, 22059)

    def test_when_nothing_fits_the_clock_stops_and_the_codec_is_muted(self):
        _FakeI2S.free = 0
        for warm in (False, True):
            stream = self._stream()
            with self.assertRaises(OSError):
                stream._open_or_reuse_i2s(44100, 2, 32768, warm)
            stream._teardown_i2s()
            self.assertEqual(_FakePWM.running, 0)
            self.assertEqual(self.calls[-1][0], "close")
            self.assertIsNone(WAVStream._warm)


class TestPlayWithLittleMemory(_I2STest):
    """Whole clips, on an output with room for less than the old 32 KB."""

    PATH = "/tmp/test_audio_i2s_buffer.wav"

    def _write_wav(self, rate, channels, ms):
        n = rate * ms // 1000 * channels * 2
        with open(self.PATH, "wb") as f:
            f.write(b"RIFF" + struct.pack("<I", 36 + n) + b"WAVEfmt ")
            f.write(struct.pack("<IHHIIHH", 16, 1, channels, rate, rate * channels * 2, channels * 2, 16))
            f.write(b"data" + struct.pack("<I", n) + bytearray(n))
        return n

    def _play(self, stream_class):
        done = []
        stream = stream_class(self.PATH, 0, 100, dict(PINS), done.append)
        stream.force_pcm = True
        stream.play()
        return done

    def test_wav_plays(self):
        _FakeI2S.free = 20000
        n = self._write_wav(44100, 2, 100)
        self.assertEqual(self._play(WAVStream), ["Finished: " + self.PATH])
        self.assertEqual(_FakeI2S.written, n)

    def test_mp3_like_lightning_piggys_plays(self):
        _FakeI2S.free = 20000
        self._write_wav(16000, 1, 100)  # only has to exist: the decoder is a fake
        old_info, old_dec = stream_mp3.get_info, sys.modules.get("mp3dec")
        stream_mp3.get_info = lambda path: {
            "sample_rate": 16000, "channels": 1, "total_samples": 1600, "duration_ms": 100}
        sys.modules["mp3dec"] = _FakeMp3dec
        try:
            done = self._play(MP3Stream)
        finally:
            stream_mp3.get_info = old_info
            if old_dec is None:
                del sys.modules["mp3dec"]
            else:
                sys.modules["mp3dec"] = old_dec
        self.assertEqual(done, ["Finished: " + self.PATH])
        self.assertEqual(_FakeI2S.written, 3200)
        self.assertEqual(_FakeI2S.tried, [8192])


if __name__ == "__main__":
    unittest.main()
