"""
A codec's master clock (MCLK), which the board makes with PWM.

Normally it runs only while a clip plays or a recording is made. Without it,
the output of the ES8311 on the Waveshare ESP32-S3-Touch-LCD-3.5 slowly drifts,
and it jumps back when the clock returns: a click before the sound. Nothing
after 1 s without the clock, loud after 3 s, loudest after minutes. Muting the
codec does not help, because that only silences the digital signal.

A board with such a codec calls keep() once at boot. The clock then never
stops, and a different sample rate only changes its frequency.
"""

_kept = {}  # pin number -> [PWM, frequency]


class _KeptClock:
    """What start() returns for a clock that is kept: deinit() leaves it on."""

    def deinit(self):
        pass


def _new(pin, freq, duty):
    from machine import PWM, Pin
    pwm = PWM(Pin(pin, Pin.OUT))
    pwm.freq(freq)
    pwm.duty_u16(duty)
    return pwm


def start(pin, freq, duty=32768):
    """Start the clock on this pin. Call deinit() on the result when done."""
    kept = _kept.get(pin)
    if kept is None:
        return _new(pin, freq, duty)
    # Do not create the Pin again: that disconnects the running PWM from it.
    if kept[1] != freq:
        kept[0].freq(freq)
        kept[1] = freq
    return _KeptClock()


def keep(pin, freq, duty=32768):
    """Start the clock on this pin and never stop it."""
    if pin not in _kept:
        _kept[pin] = [_new(pin, freq, duty), freq]
