"""Host tests for the AW9523B and AW88298 drivers of the M5Stack CoreS3 SE.

Run with: python3 tests/cpython_m5stack_cores3_se.py
"""

import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch


DRIVERS = Path(__file__).resolve().parents[1] / "internal_filesystem/lib/drivers"


def load(path):
    micropython = types.SimpleNamespace(const=lambda value: value)
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"micropython": micropython}):
        spec.loader.exec_module(module)
    return module


aw9523 = load(DRIVERS / "io_expander/aw9523.py")
aw88298 = load(DRIVERS / "codec/aw88298.py")


class FakeI2C:
    def __init__(self, registers=None):
        self.registers = dict(registers or {})
        self.written = []

    def readfrom_mem(self, address, reg, count):
        return bytes(self.registers.get(reg + i, 0) for i in range(count))

    def writeto_mem(self, address, reg, data):
        self.written.append((address, reg, bytes(data)))
        self.registers[reg] = data[0]


class AW9523Tests(unittest.TestCase):
    def setUp(self):
        self.i2c = FakeI2C({0x10: 0x23, 0x02: 0x02, 0x03: 0x80})
        self.chip = aw9523.AW9523(self.i2c)

    def test_another_chip(self):
        with self.assertRaises(RuntimeError):
            aw9523.AW9523(FakeI2C({0x10: 0x00}))

    def test_outputs_on_both_ports_keep_the_others(self):
        self.chip.set_output(0, True)
        self.chip.set_output(9, True)
        self.assertEqual(self.i2c.registers[0x02], 0x03)
        self.assertEqual(self.i2c.registers[0x03], 0x82)
        self.chip.set_output(15, False)
        self.assertEqual(self.i2c.registers[0x02], 0x03)
        self.assertEqual(self.i2c.registers[0x03], 0x02)

    def test_directions(self):
        self.chip.configure(0x0C18)
        self.assertEqual(self.i2c.registers[0x04], 0x18)
        self.assertEqual(self.i2c.registers[0x05], 0x0C)
        self.assertEqual(self.i2c.registers[0x11], 0x10)

    def test_inputs(self):
        self.i2c.registers.update({0x00: 0x10, 0x01: 0x04})
        self.assertEqual([p for p in range(16) if self.chip.get_input(p)], [4, 10])

    def test_interrupt_from_one_pin(self):
        self.chip.enable_interrupts(1 << 10)
        self.assertEqual(self.i2c.registers[0x06], 0xFF)
        self.assertEqual(self.i2c.registers[0x07], 0xFB)


class AW88298Tests(unittest.TestCase):
    def rate_bits(self, rate):
        i2c = FakeI2C()
        amp = aw88298.AW88298(i2c)
        amp.set_sample_rate(rate)
        amp.enable()
        values = {reg: data for _, reg, data in i2c.written}
        self.assertEqual(values[0x06][0], 0x14)
        return values[0x06][1]

    def test_sample_rates(self):
        for rate, bits in ((8000, 0), (11025, 1), (16000, 3), (22050, 4), (24000, 5),
                           (32000, 6), (44100, 7), (48000, 8), (96000, 9)):
            with self.subTest(rate=rate):
                self.assertEqual(self.rate_bits(rate), 0xC0 | bits)

    def test_nearest_rate(self):
        self.assertEqual(self.rate_bits(44000), 0xC7)

    def test_i2s_rate(self):
        amp = aw88298.AW88298(FakeI2C())
        for rate, i2s_rate in ((16000, 16000), (22050, 22059), (44100, 44118), (48000, 48000)):
            self.assertEqual(amp.set_sample_rate(rate), i2s_rate)

    def test_volume_is_reduced(self):
        i2c = FakeI2C()
        aw88298.AW88298(i2c).enable()
        self.assertIn((0x36, 0x0C, b"\x30\x64"), i2c.written)

    def test_registers_are_16_bit(self):
        i2c = FakeI2C()
        aw88298.AW88298(i2c).disable()
        self.assertEqual(i2c.written, [(0x36, 0x04, b"\x40\x00")])


if __name__ == "__main__":
    unittest.main()
