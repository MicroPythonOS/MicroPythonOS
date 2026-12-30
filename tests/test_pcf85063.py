"""Unit tests for the PCF85063 RTC driver."""

import unittest

from drivers.rtc.pcf85063 import PCF85063, REG_CTRL1, REG_SEC


class _FakeMachineI2C:
    def __init__(self):
        self.regs = bytearray(16)

    def readfrom_mem(self, addr, reg, count):
        return bytes(self.regs[reg:reg + count])

    def writeto_mem(self, addr, reg, data):
        for i, b in enumerate(data):
            self.regs[reg + i] = b


class _FakeDeviceI2C:
    def __init__(self):
        self.regs = bytearray(16)

    def read_mem(self, reg, buf):
        for i in range(len(buf)):
            buf[i] = self.regs[reg + i]

    def write_mem(self, reg, data):
        for i, b in enumerate(data):
            self.regs[reg + i] = b


class TestPCF85063(unittest.TestCase):

    def test_roundtrip_machine_i2c(self):
        bus = _FakeMachineI2C()
        rtc = PCF85063(bus)
        expected = (2026, 12, 30, 2, 15, 42, 9)
        rtc.datetime(expected)
        self.assertEqual(bus.regs[REG_CTRL1] & 0x20, 0)
        self.assertFalse(rtc.oscillator_stopped())
        self.assertEqual(rtc.datetime(), expected)

    def test_roundtrip_device_i2c_and_os_flag(self):
        dev = _FakeDeviceI2C()
        dev.regs[REG_SEC] = 0x80 | 0x35
        rtc = PCF85063(dev)
        self.assertTrue(rtc.oscillator_stopped())
        expected = (2026, 1, 5, 0, 8, 59, 58)
        rtc.datetime(expected)
        self.assertFalse(rtc.oscillator_stopped())
        self.assertEqual(rtc.datetime(), expected)


if __name__ == "__main__":
    unittest.main()
