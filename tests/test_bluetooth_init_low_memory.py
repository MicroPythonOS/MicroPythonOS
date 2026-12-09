"""
bluetooth.BLE().active(True) must not reset the board when internal RAM is low.

ESP-IDF's nimble_port_init() returns an error such as ESP_ERR_NO_MEM (0x101)
when the Bluetooth controller cannot get the internal RAM it needs. MicroPython
1.27 ignored that value and carried on with a half-initialised NimBLE, and the
board reset. This was seen on a Waveshare ESP32-S3-Touch-LCD-2 running
Lightning Piggy, with 45 KB of internal RAM free and a largest block of 19 KB.
With patches/micropython_nimble_init_error.patch, active(True) raises OSError
instead, and Bluetooth starts normally once the memory is back.

The tests fill internal RAM with the stacks of blocked threads (FreeRTOS always
takes a task stack from internal RAM), so they behave the same on every board.
On the official 0.23.1 firmware (no fix) the first test failed and the board
reset during the second.

Device only (the desktop build has no bluetooth module):
    ./scripts/test_runner.py tests/test_bluetooth_init_low_memory.py --ondevice
"""

import sys
import time
import unittest

try:
    import bluetooth
    import esp32
    import _thread
except ImportError:
    bluetooth = None

_ON_DEVICE = sys.platform == "esp32" and bluetooth is not None

_ENOMEM = 12
_MIN_THREAD_STACK = 4096  # ports/esp32/mpthreadport.c MP_THREAD_MIN_STACK_SIZE
_MAX_THREAD_STACK = 32 * 1024
# Lightning Piggy leaves 46-55 KB free on a Waveshare ESP32-S3-Touch-LCD-2: the
# controller starts there, but the 6 KB NimBLE host stack no longer fits.
_PARTIAL_FILL_FROM = 64 * 1024
_PARTIAL_FILL_TO = 24 * 1024
_PARTIAL_FILL_STEP = 4 * 1024
_LEAK_TOLERANCE = 2048


def _internal_heap():
    """Return (free bytes, largest free block) of internal data RAM."""
    # The PSRAM region is several MB; the internal regions are all below 1 MB.
    regions = [r for r in esp32.idf_heap_info(esp32.HEAP_DATA) if r[0] < 1024 * 1024]
    return sum(r[1] for r in regions), max(r[2] for r in regions)


class _InternalRamFiller:
    """Holds internal RAM in the stacks of threads that wait on a lock."""

    def __init__(self):
        self._gate = _thread.allocate_lock()
        self._gate.acquire()
        self._count_lock = _thread.allocate_lock()
        self.threads = 0
        self._running = 0

    def _hold(self):
        self._gate.acquire()
        self._gate.release()
        with self._count_lock:
            self._running -= 1

    def fill(self, leave=0):
        """Start threads until not even the smallest thread stack fits, or until
        only about `leave` bytes are free (then with the smallest stacks, so the
        largest free blocks stay)."""
        old_size = _thread.stack_size()
        try:
            while True:
                free, largest = _internal_heap()
                if leave:
                    if free - _MIN_THREAD_STACK - 1024 < leave:
                        break
                    size = _MIN_THREAD_STACK
                else:
                    # Leave room for the task control block next to the stack.
                    size = min(_MAX_THREAD_STACK, (largest - 1024) // 1024 * 1024)
                if size < _MIN_THREAD_STACK:
                    break
                _thread.stack_size(size)
                try:
                    _thread.start_new_thread(self._hold, ())
                except (OSError, MemoryError):
                    break
                with self._count_lock:
                    self._running += 1
                self.threads += 1
        finally:
            _thread.stack_size(old_size)

    def release(self, timeout_ms=3000):
        """Let every thread exit, then give FreeRTOS time to free the stacks."""
        self._gate.release()
        start = time.ticks_ms()
        while self._running > 0 and time.ticks_diff(time.ticks_ms(), start) < timeout_ms:
            time.sleep_ms(10)
        # Deleted tasks' stacks are freed by the idle task.
        time.sleep_ms(200)


def _start_ble(ble):
    """Return None when Bluetooth started, or the errno of the OSError."""
    try:
        ble.active(True)
    except OSError as e:
        return e.args[0]
    return None


class TestBluetoothInitLowMemory(unittest.TestCase):
    """Starting Bluetooth without enough internal RAM raises, it does not reset."""

    def setUp(self):
        if _ON_DEVICE:
            self.ble = bluetooth.BLE()
            self.ble.active(False)

    def tearDown(self):
        if _ON_DEVICE:
            self.ble.active(False)

    @unittest.skipUnless(_ON_DEVICE, "needs an ESP32 with the bluetooth module")
    def test_active_raises_enomem_when_internal_ram_is_full(self):
        filler = _InternalRamFiller()
        try:
            filler.fill()
            free, largest = _internal_heap()
            print(
                "internal RAM left: %d bytes free, largest block %d, %d threads holding the rest"
                % (free, largest, filler.threads)
            )
            # A firmware without the fix resets in active(True): give the
            # console time to send the line above first.
            time.sleep_ms(800)
            error = _start_ble(self.ble)
            active = self.ble.active()
        finally:
            filler.release()
        self.assertTrue(filler.threads > 0, "no thread could be started to fill internal RAM")
        self.assertEqual(error, _ENOMEM, "active(True) with %d bytes of internal RAM: errno %s" % (free, error))
        self.assertFalse(active, "Bluetooth reports active after a failed start")

    @unittest.skipUnless(_ON_DEVICE, "needs an ESP32 with the bluetooth module")
    def test_bluetooth_starts_after_a_failed_start(self):
        if _start_ble(self.ble) is not None:
            self.skipTest("this board cannot start Bluetooth even before the test fills its RAM")
        self.ble.active(False)

        filler = _InternalRamFiller()
        try:
            filler.fill()
            error = _start_ble(self.ble)
        finally:
            filler.release()
        self.assertEqual(error, _ENOMEM, "the start with full internal RAM did not fail with ENOMEM")

        self.assertIsNone(_start_ble(self.ble), "Bluetooth did not start once the RAM was free")
        self.assertTrue(self.ble.active())
        self.assertEqual(len(self.ble.config("mac")[1]), 6)

    @unittest.skipUnless(_ON_DEVICE, "needs an ESP32 with the bluetooth module")
    def test_failed_start_gives_back_its_memory(self):
        if _start_ble(self.ble) is not None:
            self.skipTest("this board cannot start Bluetooth even before the test fills its RAM")
        self.ble.active(False)

        for leave in range(_PARTIAL_FILL_FROM, _PARTIAL_FILL_TO, -_PARTIAL_FILL_STEP):
            filler = _InternalRamFiller()
            try:
                filler.fill(leave=leave)
                before = _internal_heap()
                error = _start_ble(self.ble)
                after = _internal_heap()
            finally:
                filler.release()
            print("internal RAM (free, largest) before %s, after %s, errno %s" % (before, after, error))
            if error is not None:
                break
            self.ble.active(False)
        else:
            self.skipTest("Bluetooth started at every fill level")
        self.assertTrue(
            after[0] >= before[0] - _LEAK_TOLERANCE,
            "the failed start kept %d bytes of internal RAM" % (before[0] - after[0]),
        )
        self.assertIsNone(_start_ble(self.ble), "Bluetooth did not start after the failed start")
        self.assertTrue(self.ble.active())
