"""A codec's master clock normally runs only while its output or input is open.
A board can keep it running: the 3.5" Waveshare's ES8311 clicks when the clock
starts again, louder the longer it was off."""

import sys
import unittest

import mpos.audio.mclk as mclk
import mpos.audio.stream_wav as stream_wav
from mpos.audio.stream_wav import WAVStream


class _Pin:
    OUT = 1
    created = []

    def __init__(self, number, mode=None):
        self.number = number
        _Pin.created.append(number)
        # What the ESP32 port does: the pin no longer carries the PWM signal.
        for pwm in _PWM.all:
            if pwm.pin.number == number:
                pwm.connected = False


class _PWM:
    all = []

    def __init__(self, pin):
        self.pin = pin
        self.connected = True
        self.running = True
        self.freqs = []
        self.duty = None
        _PWM.all.append(self)

    def freq(self, value):
        self.freqs.append(value)

    def duty_u16(self, value):
        self.duty = value

    def deinit(self):
        self.running = False


class _I2S:
    TX = 0
    MONO = 1
    STEREO = 2

    def __init__(self, *args, **kwargs):
        pass

    def write(self, buf):
        return len(buf)

    def deinit(self):
        pass


class _Machine:
    Pin = _Pin
    PWM = _PWM
    I2S = _I2S


class _MclkTest(unittest.TestCase):

    def setUp(self):
        _Pin.created = []
        _PWM.all = []
        mclk._kept.clear()
        self._old = (sys.modules.get("machine"), stream_wav.machine)
        sys.modules["machine"] = _Machine
        stream_wav.machine = _Machine

    def tearDown(self):
        mclk._kept.clear()
        WAVStream._warm = None
        WAVStream._warm_busy = False
        old, stream_wav.machine = self._old
        if old is None:
            del sys.modules["machine"]
        else:
            sys.modules["machine"] = old


class TestMclk(_MclkTest):

    def test_a_normal_clock_stops_with_its_user(self):
        clock = mclk.start(12, 4096000)
        self.assertEqual(_PWM.all[0].freqs, [4096000])
        self.assertEqual(_PWM.all[0].duty, 32768)
        clock.deinit()
        self.assertFalse(_PWM.all[0].running)
        mclk.start(12, 4096000)
        self.assertEqual(len(_PWM.all), 2)

    def test_a_kept_clock_never_stops(self):
        mclk.keep(12, 4096000)
        for rate in (16000, 44100, 44100, 16000):
            mclk.start(12, rate * 256).deinit()
        self.assertEqual(len(_PWM.all), 1)
        self.assertTrue(_PWM.all[0].running)

    def test_a_kept_clock_stays_connected_to_its_pin(self):
        mclk.keep(12, 4096000)
        mclk.start(12, 4096000)
        self.assertTrue(_PWM.all[0].connected)
        self.assertEqual(_Pin.created, [12])

    def test_a_kept_clock_follows_the_sample_rate(self):
        mclk.keep(12, 4096000)
        mclk.start(12, 4096000)  # the same: not touched
        mclk.start(12, 11289600)
        self.assertEqual(_PWM.all[0].freqs, [4096000, 11289600])

    def test_keeping_it_twice_starts_it_once(self):
        mclk.keep(12, 4096000)
        mclk.keep(12, 4096000)
        self.assertEqual(len(_PWM.all), 1)

    def test_only_the_kept_pin_is_kept(self):
        mclk.keep(12, 4096000)
        mclk.start(13, 4096000).deinit()
        self.assertEqual([p.running for p in _PWM.all], [True, False])


class TestPlayer(_MclkTest):

    def _open_and_close(self, rate):
        stream = WAVStream("x.wav", 0, 100, {"mck": 12, "sck": 13, "ws": 15, "sd": 16}, None)
        stream._open_or_reuse_i2s(rate, 1, 8192, False)
        during = [(p.running, p.connected) for p in _PWM.all]
        stream._teardown_i2s()
        return during

    def test_without_a_kept_clock_each_clip_starts_its_own(self):
        self.assertEqual(self._open_and_close(16000), [(True, True)])
        self._open_and_close(16000)
        self.assertEqual([p.running for p in _PWM.all], [False, False])

    def test_with_a_kept_clock_clips_only_change_its_rate(self):
        mclk.keep(12, 16000 * 256)
        for rate in (16000, 44100, 16000):
            self.assertEqual(self._open_and_close(rate), [(True, True)])
        self.assertTrue(_PWM.all[0].running)
        self.assertEqual(_PWM.all[0].freqs, [4096000, 11289600, 4096000])


if __name__ == "__main__":
    unittest.main()
