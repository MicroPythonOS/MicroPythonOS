# AW88298 I2S speaker amplifier. It has no MCLK: it runs from BCLK and has to be
# told the sample rate. Register values from M5Stack's M5Unified.

from micropython import const

I2C_ADDR = const(0x36)

_REG_SYSCTRL = const(0x04)
_REG_SYSCTRL2 = const(0x05)
_REG_I2SCTRL = const(0x06)
_REG_VOLUME = const(0x0C)
_REG_BOOST = const(0x61)

_SAMPLE_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000, 96000)

# The amplifier loses lock on the uneven BCLK that the ESP32-S3 makes at these
# rates. 0.04% faster, the clock divider is a simple fraction and it holds.
_STEADY_RATES = {11025: 11029, 22050: 22059, 44100: 44118}


class AW88298:
    def __init__(self, i2c, address=I2C_ADDR):
        self.i2c = i2c
        self.address = address
        self._rate_index = 3

    def _write(self, reg, value):
        self.i2c.writeto_mem(self.address, reg, bytes([value >> 8, value & 0xFF]))

    def set_sample_rate(self, rate):
        """Choose the nearest rate the chip has. enable() applies it. Returns
        the rate to run I2S at."""
        best = 0
        for i, candidate in enumerate(_SAMPLE_RATES):
            if abs(candidate - rate) < abs(_SAMPLE_RATES[best] - rate):
                best = i
        self._rate_index = best
        return _STEADY_RATES.get(rate, rate)

    def enable(self):
        self._write(_REG_BOOST, 0x0673)     # boost converter off
        self._write(_REG_SYSCTRL, 0x4040)   # powered up, I2S on
        self._write(_REG_SYSCTRL2, 0x0008)  # not muted
        self._write(_REG_I2SCTRL, 0x14C0 | self._rate_index)  # 16 bit, BCLK = 32 x rate
        self._write(_REG_VOLUME, 0x3064)    # -24 dB, Espressif's default: 0 dB is far too loud

    def disable(self):
        self._write(_REG_SYSCTRL, 0x4000)   # I2S off
