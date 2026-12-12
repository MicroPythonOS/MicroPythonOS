import importlib.util
from pathlib import Path
import sys
import threading
import types
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "internal_filesystem/lib/drivers/lora/sx1262.py"

CS_PIN = 9
BUSY_PIN = 13
STATUS_OK = 0x22  # standby, no command error
STATUS_CMD_FAILED = 0x2A  # standby, "command processing error"


class FakeClock:
    def __init__(self):
        self.ms = 0

    def ticks_ms(self):
        return self.ms

    def ticks_us(self):
        return self.ms * 1000

    def ticks_diff(self, a, b):
        return a - b

    def sleep_ms(self, ms):
        self.ms += ms

    def sleep_us(self, us):
        pass


def load_driver(events, busy_reads=0):
    """The real sx1262 driver, with fake machine/micropython/time modules.

    events collects ("cs", level), ("busy",) and the SPI fakes' entries, in order.
    BUSY reads high for the first busy_reads reads, then low."""
    state = {"busy_reads": busy_reads}

    class Pin:
        IN = 0
        OUT = 1

        def __init__(self, number, mode=None, **kwargs):
            self.number = number

        def value(self, level=None):
            if level is not None:
                if self.number == CS_PIN:
                    events.append(("cs", level))
                return None
            if self.number == BUSY_PIN:
                events.append(("busy",))
                if state["busy_reads"] > 0:
                    state["busy_reads"] -= 1
                    return 1
            return 0

    machine = types.ModuleType("machine")
    machine.Pin = Pin
    micropython = types.ModuleType("micropython")
    micropython.const = lambda value: value
    clock = FakeClock()
    fake_time = types.ModuleType("time")
    for name in ("ticks_ms", "ticks_us", "ticks_diff", "sleep_ms", "sleep_us"):
        setattr(fake_time, name, getattr(clock, name))

    with patch.dict(sys.modules, {"machine": machine, "micropython": micropython, "time": fake_time}):
        spec = importlib.util.spec_from_file_location("sx1262_under_test", DRIVER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


class HardwareCsSPI:
    """An SPI.Device created with cs=<pin>: ESP-IDF asserts CS for each transfer.

    reply(tx) gives the bytes the chip shifts back. lock() must not be used: it raises
    instead of waiting and, held across Python code, deadlocks against a display flush."""

    def __init__(self, events, reply=None):
        self.events = events
        self.reply = reply or (lambda tx: bytes([STATUS_OK] * len(tx)))

    def write_readinto(self, tx, rx):
        self.events.append(("xfer", bytes(tx)))
        rx[:] = self.reply(bytes(tx))

    def lock(self):
        raise AssertionError("the driver must not lock the SPI bus")

    def unlock(self):
        raise AssertionError("the driver must not lock the SPI bus")


class ManualCsSPI:
    """An SPI.Device created with cs=-1, as fri3d_2026 uses: the driver drives CS."""

    def __init__(self, events, fail_on_write=False):
        self.events = events
        self.fail_on_write = fail_on_write

    def write(self, data):
        if self.fail_on_write:
            raise OSError("bus error")
        self.events.append(("write", bytes(data)))

    def read(self, n, write=0x00):
        self.events.append(("read", write))
        return bytes([STATUS_OK] * n)

    def lock(self):
        raise AssertionError("the driver must not lock the SPI bus")


def make_chip(module, spi, cs_pin):
    return module.SX126X(spi, irq=45, rst=17, gpio=BUSY_PIN, cs_pin=cs_pin)


class HardwareChipSelectTests(unittest.TestCase):
    def test_a_command_is_one_transfer_and_no_pin_is_driven(self):
        events = []
        module = load_driver(events)
        chip = make_chip(module, HardwareCsSPI(events), cs_pin=None)
        events.clear()

        result = chip.SPIwriteCommand([0x80], 1, [0x00], 1)  # SetStandby(RC)

        self.assertEqual(result, 0)
        self.assertEqual([e for e in events if e[0] == "xfer"], [("xfer", b"\x80\x00")])
        self.assertNotIn(("cs", 0), events)

    def test_a_read_command_gets_its_data_from_the_same_transfer(self):
        events = []
        module = load_driver(events)
        # ReadRegister: 3 command bytes, a status byte, then the data
        spi = HardwareCsSPI(events, reply=lambda tx: bytes([0, 0, 0, STATUS_OK, 0xAB, 0xCD]))
        chip = make_chip(module, spi, cs_pin=None)
        events.clear()
        data = [0, 0]

        self.assertEqual(chip.SPIreadCommand([0x1D, 0x07, 0x40], 3, data, 2), 0)

        self.assertEqual(data, [0xAB, 0xCD])
        self.assertEqual([e for e in events if e[0] == "xfer"], [("xfer", b"\x1d\x07\x40\x00\x00\x00")])

    def test_a_failed_command_is_reported(self):
        events = []
        module = load_driver(events)
        spi = HardwareCsSPI(events, reply=lambda tx: bytes([STATUS_OK, STATUS_CMD_FAILED]))
        chip = make_chip(module, spi, cs_pin=None)

        self.assertEqual(chip.SPIwriteCommand([0x80], 1, [0x00], 1), module._ERR_SPI_CMD_FAILED)

    def test_a_silent_chip_is_reported(self):
        events = []
        module = load_driver(events)
        spi = HardwareCsSPI(events, reply=lambda tx: bytes(len(tx)))  # all 0x00
        chip = make_chip(module, spi, cs_pin=None)
        data = [0]

        self.assertEqual(chip.SPIreadCommand([0x1D, 0x07, 0x40], 3, data, 1), module._ERR_CHIP_NOT_FOUND)
        self.assertEqual(data, [0])

    def test_busy_is_waited_out_before_the_transfer(self):
        events = []
        module = load_driver(events, busy_reads=3)
        chip = make_chip(module, HardwareCsSPI(events), cs_pin=None)
        events.clear()

        chip.SPIwriteCommand([0x80], 1, [0x00], 1)

        xfer = next(i for i, e in enumerate(events) if e[0] == "xfer")
        self.assertGreaterEqual(events[:xfer].count(("busy",)), 4)  # 3 high reads, then low

    def test_commands_from_two_threads_wait_for_each_other(self):
        events = []
        module = load_driver(events)
        first_inside = threading.Event()
        release_first = threading.Event()
        spi = HardwareCsSPI(events)
        transfers = {"n": 0, "inside": 0, "most_inside": 0}
        original = spi.write_readinto

        def slow_first_transfer(tx, rx):
            transfers["n"] += 1
            transfers["inside"] += 1
            transfers["most_inside"] = max(transfers["most_inside"], transfers["inside"])
            if transfers["n"] == 1:
                first_inside.set()
                release_first.wait(2)
            original(tx, rx)
            transfers["inside"] -= 1

        spi.write_readinto = slow_first_transfer
        chip = make_chip(module, spi, cs_pin=None)
        errors = []

        def command():
            try:
                chip.SPIwriteCommand([0x80], 1, [0x00], 1)
            except Exception as e:  # noqa: BLE001 - report any failure from the thread
                errors.append(e)

        first = threading.Thread(target=command)
        first.start()
        self.assertTrue(first_inside.wait(2))
        second = threading.Thread(target=command)
        second.start()
        second.join(0.2)
        self.assertTrue(second.is_alive(), "second command did not wait for the first")
        release_first.set()
        first.join(2)
        second.join(2)

        self.assertEqual(errors, [])
        self.assertEqual(transfers["n"], 2)
        self.assertEqual(transfers["most_inside"], 1)


class ManualChipSelectTests(unittest.TestCase):
    def test_chip_select_frames_the_bytes_without_locking_the_bus(self):
        events = []
        module = load_driver(events)
        chip = make_chip(module, ManualCsSPI(events), cs_pin=CS_PIN)
        events.clear()

        self.assertEqual(chip.SPIwriteCommand([0x80], 1, [0x00], 1), 0)

        cs_low, cs_high = events.index(("cs", 0)), events.index(("cs", 1))
        transfers = [i for i, e in enumerate(events) if e[0] in ("write", "read")]
        self.assertTrue(transfers)
        self.assertTrue(all(cs_low < i < cs_high for i in transfers), events)

    def test_chip_select_is_released_when_a_transfer_fails(self):
        events = []
        module = load_driver(events)
        chip = make_chip(module, ManualCsSPI(events, fail_on_write=True), cs_pin=CS_PIN)
        events.clear()

        with self.assertRaises(OSError):
            chip.SPIwriteCommand([0x80], 1, [0x00], 1)

        self.assertEqual(events[-1], ("cs", 1))


if __name__ == "__main__":
    unittest.main()
