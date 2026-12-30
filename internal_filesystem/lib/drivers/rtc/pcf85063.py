"""Driver for the NXP PCF85063 real-time clock."""

from micropython import const

I2C_ADDR = const(0x51)
REG_CTRL1 = const(0x00)
REG_CTRL2 = const(0x01)
REG_SEC = const(0x04)

_CTRL1_STOP = const(0x20)
_SEC_OS_FLAG = const(0x80)


class PCF85063:
    def __init__(self, i2c, addr=I2C_ADDR):
        self._i2c = i2c
        self._addr = addr
        self._os_flag = False

    def _read_regs(self, reg, count):
        if hasattr(self._i2c, "read_mem"):
            buf = bytearray(count)
            self._i2c.read_mem(reg, buf=buf)
            return buf
        return self._i2c.readfrom_mem(self._addr, reg, count)

    def _write_regs(self, reg, data):
        if hasattr(self._i2c, "write_mem"):
            self._i2c.write_mem(reg, data)
            return
        self._i2c.writeto_mem(self._addr, reg, data)

    @staticmethod
    def _bcd2dec(bcd):
        return ((bcd >> 4) * 10) + (bcd & 0x0F)

    @staticmethod
    def _dec2bcd(dec):
        return ((dec // 10) << 4) + (dec % 10)

    def oscillator_stopped(self):
        return bool(self._read_regs(REG_SEC, 1)[0] & _SEC_OS_FLAG)

    def datetime(self, dt=None):
        """Get or set datetime as (year, month, day, weekday, hour, minute, second)."""
        if dt is None:
            data = self._read_regs(REG_SEC, 7)
            self._os_flag = bool(data[0] & _SEC_OS_FLAG)
            sec = self._bcd2dec(data[0] & 0x7F)
            mins = self._bcd2dec(data[1] & 0x7F)
            hr = self._bcd2dec(data[2] & 0x3F)
            day = self._bcd2dec(data[3] & 0x3F)
            wday = data[4] & 0x07
            mon = self._bcd2dec(data[5] & 0x1F)
            yr = self._bcd2dec(data[6]) + 2000
            return (yr, mon, day, wday, hr, mins, sec)
        ctrl1 = self._read_regs(REG_CTRL1, 1)[0]
        self._write_regs(REG_CTRL1, bytes([ctrl1 | _CTRL1_STOP]))
        buf = bytes([
            self._dec2bcd(dt[6] % 60),
            self._dec2bcd(dt[5] % 60),
            self._dec2bcd(dt[4] % 24),
            self._dec2bcd(dt[2] % 32),
            dt[3] & 0x07,
            self._dec2bcd(dt[1] % 13),
            self._dec2bcd(dt[0] % 100),
        ])
        self._write_regs(REG_SEC, buf)
        self._write_regs(REG_CTRL1, bytes([ctrl1 & ~_CTRL1_STOP]))
        self._os_flag = False
