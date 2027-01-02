from micropython import const

_REG_INPUT = const(0x00)      # port 0, port 1 is the next register
_REG_OUTPUT = const(0x02)
_REG_DIRECTION = const(0x04)  # 1 = input
_REG_INT_MASK = const(0x06)   # 1 = no interrupt
_REG_ID = const(0x10)
_REG_CONTROL = const(0x11)
_REG_MODE = const(0x12)       # 1 = GPIO, 0 = LED driver

_CHIP_ID = const(0x23)
_PORT0_PUSH_PULL = const(0x10)


class AW9523:
    """AW9523B 16-pin I2C IO expander. Pins 0-7 are P0_0-P0_7, 8-15 are P1_0-P1_7.

    The chip keeps its outputs when only the ESP32 restarts, so the state is
    read back and not assumed.
    """

    def __init__(self, i2c, address=0x58):
        self.i2c = i2c
        self.address = address
        if self._read(_REG_ID) != _CHIP_ID:
            raise RuntimeError("AW9523B not found")
        self._output = self._read16(_REG_OUTPUT)

    def _read(self, reg):
        return self.i2c.readfrom_mem(self.address, reg, 1)[0]

    def _write(self, reg, value):
        self.i2c.writeto_mem(self.address, reg, bytes([value]))

    def _read16(self, reg):
        return self._read(reg) | self._read(reg + 1) << 8

    def _write16(self, reg, value):
        self._write(reg, value & 0xFF)
        self._write(reg + 1, value >> 8)

    def configure(self, inputs):
        """Make the pins in this bit mask inputs and the others push-pull
        outputs. Set the outputs first, so that they start at the right level."""
        self._write(_REG_CONTROL, _PORT0_PUSH_PULL)
        self._write16(_REG_MODE, 0xFFFF)
        self._write16(_REG_DIRECTION, inputs)

    def set_output(self, pin, value):
        if value:
            self._output |= 1 << pin
        else:
            self._output &= ~(1 << pin)
        port = pin >> 3
        self._write(_REG_OUTPUT + port, self._output >> (port * 8) & 0xFF)

    def get_input(self, pin):
        return bool(self._read(_REG_INPUT + (pin >> 3)) >> (pin & 7) & 1)

    def enable_interrupts(self, pins):
        """Pull INTN low when a pin in this bit mask changes, and for no others."""
        self._write16(_REG_INT_MASK, ~pins & 0xFFFF)
        self._read16(_REG_INPUT)  # clears an interrupt that is pending
