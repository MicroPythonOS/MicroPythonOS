import importlib.util
from pathlib import Path
import sys
import threading
import types
import unittest


ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "internal_filesystem/lib"
MODULE = LIB / "mpos/lora_spi.py"

STATUS_OK = 0x22
BUSY_PIN = 41
IRQ_PIN = 40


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


class FakeSPI:
    def __init__(self, events, state, reply=None):
        self.events = events
        self.state = state
        self.reply = reply or (
            lambda tx: bytes([STATUS_OK, STATUS_OK]) + bytes(max(0, len(tx) - 2))
        )

    def write_readinto(self, tx, rx):
        if self.state.get("fail_next"):
            self.state["fail_next"] = False
            self.events.append(("error", bytes(tx)))
            raise OSError("SPI failed")
        self.events.append(("xfer", bytes(tx)))
        data = self.reply(bytes(tx))
        if len(data) < len(rx):
            data = data + bytes(len(rx) - len(data))
        rx[:] = data[:len(rx)]

    def write(self, buf):
        self.events.append(("write", bytes(buf)))

    def readinto(self, buf, fill=0x00):
        self.events.append(("readinto", fill))

    def lock(self):
        raise AssertionError("the driver must not lock the SPI bus")

    def unlock(self):
        raise AssertionError("the driver must not lock the SPI bus")


def load_module(events, state, spi=None):
    class Pin:
        IN = 0
        OUT = 1
        IRQ_RISING = 1

        def __init__(self, number, mode=None, value=None, **kwargs):
            self.number = number
            self._value = value
            self.irq_calls = []
            events.append(("pin", number, mode))

        def init(self, mode=None, value=None, **kwargs):
            if value is not None:
                self._value = value
            events.append(("pin_init", self.number, mode))

        def __call__(self, value=None):
            if value is not None:
                self._value = value
                events.append(("pin_set", self.number, value))
                return None
            if self.number == BUSY_PIN:
                events.append(("busy",))
                if state["busy_reads"] > 0:
                    state["busy_reads"] -= 1
                    return 1
            if self.number == IRQ_PIN:
                return self._value or 0
            return self._value or 0

        def value(self, value=None):
            return self.__call__(value)

        def irq(self, handler, trigger=None):
            self.irq_calls.append((handler, trigger))
            events.append(("irq", self.number))

    machine = types.ModuleType("machine")
    machine.Pin = Pin
    micropython = types.ModuleType("micropython")
    micropython.const = lambda value: value
    micropython.schedule = lambda fn, arg: fn(arg)
    clock = FakeClock()
    fake_time = types.ModuleType("time")
    for name in ("ticks_ms", "ticks_us", "ticks_diff", "sleep_ms", "sleep_us"):
        setattr(fake_time, name, getattr(clock, name))

    fake_spi = spi or FakeSPI(events, state)
    saved = {
        name: sys.modules.pop(name)
        for name in list(sys.modules)
        if name in ("machine", "micropython", "time")
        or name == "lora"
        or name.startswith("lora.")
    }
    sys.path.insert(0, str(LIB))
    sys.modules["machine"] = machine
    sys.modules["micropython"] = micropython
    sys.modules["time"] = fake_time
    sys.modules["lora.sx127x"] = types.ModuleType("lora.sx127x")
    sys.modules["lora.stm32wl5"] = types.ModuleType("lora.stm32wl5")
    spec = importlib.util.spec_from_file_location("mpos_lora_spi_under_test", MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, fake_spi, fake_time, saved


def make_harness(spi=None, busy_reads=0):
    events = []
    state = {"busy_reads": busy_reads, "fail_next": False}
    module, fake_spi, fake_time, saved_lora = load_module(events, state, spi)
    return events, state, module, fake_spi, saved_lora


class AdapterTests(unittest.TestCase):
    def test_write_readinto_buffers_until_cs_release_and_sends_once(self):
        events, state, module, fake_spi, saved = make_harness()
        try:
            adapter = module.LoraSPIAdapter(fake_spi)
            events.clear()
            tx = bytearray(b"\x1d\x07\x40\x00")
            rx = bytearray(4)
            adapter.cs(0)
            adapter.write_readinto(tx, rx)
            self.assertEqual([e for e in events if e[0] == "xfer"], [])
            adapter.cs(1)
            xfers = [e for e in events if e[0] == "xfer"]
            self.assertEqual(xfers, [("xfer", b"\x1d\x07\x40\x00")])
            self.assertEqual(bytes(rx), bytes([STATUS_OK, STATUS_OK, 0, 0]))
        finally:
            self._restore(saved)

    def test_write_and_readinto_are_coalesced_into_the_same_transfer(self):
        events, state, module, fake_spi, saved = make_harness()
        try:
            def reply(tx):
                return bytes([STATUS_OK, STATUS_OK, 0, 0, 0, 0]) + b"XYZ"

            fake_spi.reply = reply
            adapter = module.LoraSPIAdapter(fake_spi)
            events.clear()
            cmd = bytearray(b"\x1e\x00\x00")
            read_buf = bytearray(3)

            adapter.cs(0)
            adapter.write_readinto(cmd, cmd)
            adapter.write(b"abc")
            adapter.readinto(read_buf, 0xFF)
            adapter.cs(1)

            xfers = [e for e in events if e[0] == "xfer"]
            self.assertEqual(xfers, [("xfer", b"\x1e\x00\x00abc\xff\xff\xff")])
            self.assertEqual(bytes(read_buf), b"XYZ")
        finally:
            self._restore(saved)

    def test_abort_discards_a_partial_command(self):
        events, state, module, fake_spi, saved = make_harness()
        try:
            adapter = module.LoraSPIAdapter(fake_spi)
            events.clear()
            cmd = bytearray(b"\x80\x00")
            adapter.cs(0)
            adapter.write_readinto(cmd, cmd)
            adapter.abort()
            adapter.cs(0)
            adapter.write_readinto(cmd, cmd)
            adapter.cs(1)
            self.assertEqual([e for e in events if e[0] == "xfer"], [("xfer", b"\x80\x00")])
        finally:
            self._restore(saved)

    def _restore(self, saved):
        for name in list(sys.modules):
            if (
                name in ("machine", "micropython", "time")
                or name == "lora"
                or name.startswith("lora.")
            ):
                del sys.modules[name]
        while str(LIB) in sys.path:
            sys.path.remove(str(LIB))
        sys.modules.update(saved)


class RadioTests(unittest.TestCase):
    def make_radio(self, harness, **kwargs):
        events, state, module, fake_spi, saved = harness
        defaults = dict(irq=IRQ_PIN, busy=BUSY_PIN, dio2_rf_sw=False, tcxo_millivolts=3000)
        defaults.update(kwargs)
        radio = module.make_radio(fake_spi, **defaults)
        return radio

    def test_one_transfer_per_upstream_command(self):
        harness = make_harness()
        events, state, module, fake_spi, saved = harness
        try:
            radio = self.make_radio(harness)
            events.clear()

            radio._cmd("BB", 0x80, 0x00)  # SetStandby(RC)

            xfers = [e for e in events if e[0] == "xfer"]
            self.assertEqual(xfers, [("xfer", b"\x80\x00")])
            self.assertEqual([e for e in events if e[0] == "pin_set" and e[1] == 45], [])
        finally:
            AdapterTests._restore(self, saved)

    def test_fifo_write_is_one_command_transfer(self):
        harness = make_harness()
        events, state, module, fake_spi, saved = harness
        try:
            radio = self.make_radio(harness)
            events.clear()

            radio._cmd("BB", 0x0E, 0x00, write_buf=b"abc")

            self.assertEqual([e for e in events if e[0] == "xfer"], [("xfer", b"\x0e\x00abc")])
        finally:
            AdapterTests._restore(self, saved)

    def test_fifo_read_is_one_command_transfer_with_padding(self):
        harness = make_harness()
        events, state, module, fake_spi, saved = harness
        try:

            radio = self.make_radio(harness)

            def reply(tx):
                return bytes([STATUS_OK, STATUS_OK, 0x00]) + b"XYZ"

            fake_spi.reply = reply
            events.clear()
            read_buf = bytearray(3)

            radio._cmd("BB", 0x1E, 0x00, n_read=1, read_buf=read_buf)

            xfers = [e for e in events if e[0] == "xfer"]
            self.assertEqual(len(xfers), 1)
            tx = xfers[0][1]
            self.assertEqual(len(tx), 6)
            self.assertEqual(tx[:2], b"\x1e\x00")
            self.assertEqual(tx[3:], b"\xff\xff\xff")
            self.assertEqual(bytes(read_buf), b"XYZ")
        finally:
            AdapterTests._restore(self, saved)

    def test_busy_is_waited_out_before_the_transfer(self):
        harness = make_harness()
        events, state, module, fake_spi, saved = harness
        try:
            radio = self.make_radio(harness)
            events.clear()
            state["busy_reads"] = 3

            radio._cmd("BB", 0x80, 0x00)

            xfer = next(i for i, e in enumerate(events) if e[0] == "xfer")
            self.assertGreaterEqual(events[:xfer].count(("busy",)), 4)
        finally:
            AdapterTests._restore(self, saved)

    def test_wakeup_is_a_transfer_and_recursive_commands_do_not_deadlock(self):
        harness = make_harness()
        events, state, module, fake_spi, saved = harness
        try:
            radio = self.make_radio(harness)
            events.clear()
            radio._sleep = True

            radio._cmd("BB", 0x80, 0x00)

            xfers = [e for e in events if e[0] == "xfer"]
            wake = bytes([module._WAKEUP_FILL] * module._WAKEUP_BYTES)
            self.assertEqual(xfers[0], ("xfer", wake))
            self.assertEqual(xfers[-1], ("xfer", b"\x80\x00"))
        finally:
            AdapterTests._restore(self, saved)

    def test_exception_releases_lock_and_adapter_state(self):
        harness = make_harness()
        events, state, module, fake_spi, saved = harness
        try:
            radio = self.make_radio(harness)
            events.clear()
            state["fail_next"] = True

            with self.assertRaises(OSError):
                radio._cmd("BB", 0x80, 0x00)

            radio._cmd("BB", 0x80, 0x00)
            xfers = [e for e in events if e[0] == "xfer"]
            self.assertEqual(xfers, [("xfer", b"\x80\x00")])
        finally:
            AdapterTests._restore(self, saved)

    def test_reinit_reapplies_constructor_setup_and_aborts_partial_command(self):
        harness = make_harness()
        events, state, module, fake_spi, saved = harness
        try:
            radio = self.make_radio(harness)
            initial = [e for e in events if e[0] == "xfer"]
            self.assertTrue(initial)
            events.clear()
            radio._configured = True
            radio._rx = True
            radio._spi.cs(0)
            radio._spi.write_readinto(bytearray(b"\x80\x00"), bytearray(2))

            radio.reinit()

            reinit_xfers = [e for e in events if e[0] == "xfer"]
            self.assertEqual(reinit_xfers, initial)
            self.assertFalse(radio._configured)
            self.assertFalse(radio._rx)
            events.clear()
            radio._cmd("BB", 0x80, 0x00)
            self.assertEqual([e for e in events if e[0] == "xfer"], [("xfer", b"\x80\x00")])
        finally:
            AdapterTests._restore(self, saved)

    def test_commands_from_two_threads_wait_for_each_other(self):
        harness = make_harness()
        events, state, module, fake_spi, saved = harness
        try:
            radio = self.make_radio(harness)
            first_inside = threading.Event()
            release_first = threading.Event()
            transfers = {"n": 0, "inside": 0, "most_inside": 0}
            original = fake_spi.write_readinto

            def slow_first_transfer(tx, rx):
                transfers["n"] += 1
                transfers["inside"] += 1
                transfers["most_inside"] = max(transfers["most_inside"], transfers["inside"])
                if transfers["n"] == 1:
                    first_inside.set()
                    release_first.wait(2)
                try:
                    original(tx, rx)
                finally:
                    transfers["inside"] -= 1

            fake_spi.write_readinto = slow_first_transfer
            events.clear()
            errors = []

            def command():
                try:
                    radio._cmd("BB", 0x80, 0x00)
                except Exception as e:  # noqa: BLE001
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
        finally:
            AdapterTests._restore(self, saved)


if __name__ == "__main__":
    unittest.main()
