"""Host tests for the board detection in internal_filesystem/lib/mpos/main.py.

Run with: python3 tests/cpython_board_detection.py

The probes of other boards use pins that can be a camera's data lines here, and the
camera keeps its power through a reset. Its lines can look like an answer from every
address, or now and then from one. FakeHardware is the worst case: any line held low
answers. On an ESP32-S3 only software I2C (the T-Deck probe) does that; hardware I2C
gets single false answers while the lines move."""

import ast
from pathlib import Path
import random
import sys
import types
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / "internal_filesystem/lib/mpos/main.py"

WAVESHARE_3_5 = {(8, 7): {0x18, 0x20, 0x34, 0x38, 0x51, 0x6B}}


class FakeHardware:
    """devices: {(sda, scl): addresses that answer}; low: pins something holds low;
    letting_go: {pin: number of transfers after which its chip lets go of it};
    moving: {pin: chance that it is low when a bit is read}, from the seed."""

    def __init__(self, devices, low=(), letting_go=None, moving=None, seed=0):
        self.devices = devices
        self.low = set(low)
        self.letting_go = dict(letting_go or {})
        self.moving = dict(moving or {})
        noise = random.Random(seed)
        self.probed = []
        hardware = self

        class Pin:
            IN = 0
            OUT = 1
            PULL_UP = 2

            def __init__(self, number, mode=None, pull=None, value=None):
                self.number = number

            def init(self, mode, pull=None):
                pass

            def value(self):
                return 0

        class Bus:
            def __init__(self, id=None, sda=None, scl=None, **kwargs):
                self.sda, self.scl = sda.number, scl.number

            def answers(self, address):
                hardware.probed.append(((self.sda, self.scl), address))
                if self.scl in hardware.low:
                    return False
                if self.sda in hardware.letting_go:
                    hardware.letting_go[self.sda] -= 1
                    if hardware.letting_go[self.sda] < 0:
                        del hardware.letting_go[self.sda]
                if self.sda in hardware.low or self.sda in hardware.letting_go:
                    return True
                if self.sda in hardware.moving:
                    return noise.random() < hardware.moving[self.sda]
                return address in hardware.devices.get((self.sda, self.scl), ())

            def writeto(self, address, data):
                if not self.answers(address):
                    raise OSError(19)
                return len(data)

            def scan(self):
                return [address for address in range(0x08, 0x78) if self.answers(address)]

            def readfrom_mem(self, address, register, count, addrsize=8):
                if not self.answers(address):
                    raise OSError(19)
                if self.sda in hardware.moving:
                    chance = hardware.moving[self.sda]
                    return bytes(
                        sum((noise.random() >= chance) << bit for bit in range(8))
                        for _ in range(count))
                present = address in hardware.devices.get((self.sda, self.scl), ())
                if present and address in (0x5D, 0x14) and register == 0x8140 and addrsize == 16:
                    return b"911\x00"[:count]  # GT911 product id
                return bytes(count)

        class SoftSPI:
            def __init__(self, **kwargs):
                raise ValueError("no SPI in this test")

        self.machine = types.SimpleNamespace(
            Pin=Pin, I2C=Bus, SoftI2C=Bus, SoftSPI=SoftSPI,
            unique_id=lambda: b"\xa4\xcb\x8f\x00\x00\x00",
        )

    def detect(self, chip="ESP32S3"):
        fake_sys = types.SimpleNamespace(
            platform="esp32",
            implementation=types.SimpleNamespace(_machine="Generic %s module" % chip),
        )
        modules = {
            "machine": self.machine,
            "sys": fake_sys,
            "time": types.SimpleNamespace(sleep_ms=lambda ms: None),
        }
        functions = [
            node for node in ast.parse(MAIN.read_text()).body
            if isinstance(node, ast.FunctionDef)
        ]
        namespace = {"logger": Mock()}
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(MAIN), "exec"), namespace)
        with patch.dict(sys.modules, modules):
            return namespace["detect_board"]()


class StuckLineTests(unittest.TestCase):
    # The camera's pins on the Waveshare 3.5": Y2..Y9, VSYNC, HREF and PCLK.
    CAMERA_PINS = (45, 47, 48, 46, 42, 40, 39, 21, 17, 18, 41)

    def test_waveshare_3_5(self):
        self.assertEqual(
            FakeHardware(WAVESHARE_3_5).detect(), "waveshare_esp32_s3_touch_lcd_3_5")

    def test_waveshare_3_5_with_one_camera_line_stuck(self):
        for pin in self.CAMERA_PINS:
            with self.subTest(pin=pin):
                self.assertEqual(
                    FakeHardware(WAVESHARE_3_5, low=[pin]).detect(),
                    "waveshare_esp32_s3_touch_lcd_3_5")

    def test_waveshare_3_5_with_all_camera_lines_stuck(self):
        self.assertEqual(
            FakeHardware(WAVESHARE_3_5, low=self.CAMERA_PINS).detect(),
            "waveshare_esp32_s3_touch_lcd_3_5")

    def test_waveshare_3_5_with_a_moving_href_line(self):
        # HREF (GPIO18) changes during the T-Deck probe's scan.
        for chance in (0.05, 0.25, 0.5, 0.75, 0.95):
            for seed in range(60):
                with self.subTest(chance=chance, seed=seed):
                    hardware = FakeHardware(WAVESHARE_3_5, moving={18: chance}, seed=seed)
                    self.assertEqual(hardware.detect(), "waveshare_esp32_s3_touch_lcd_3_5")

    def test_device_that_lets_go_of_the_line(self):
        # Reset halfway through a read, a chip holds SDA low until it has seen
        # enough clocks. The board is still the right one.
        for transfers in (1, 2):
            with self.subTest(transfers=transfers):
                hardware = FakeHardware(
                    {(16, 15): {0x38}}, letting_go={16: transfers})
                self.assertEqual(hardware.detect(), "freenove_esp32s3_display")


    def test_single_false_answer(self):
        for pin in (39, 47):
            with self.subTest(pin=pin):
                hardware = FakeHardware(WAVESHARE_3_5, letting_go={pin: 1})
                self.assertEqual(hardware.detect(), "waveshare_esp32_s3_touch_lcd_3_5")


class KnownBoardTests(unittest.TestCase):
    BOARDS = {
        "lilygo_t_deck": {(18, 8): {0x5D, 0x55}},
        "lilygo_t_watch_s3_plus": {(10, 11): {0x19, 0x34, 0x51, 0x5A}},
        "unihiker_k10": {(47, 48): {0x20}},
        "matouch_esp32_s3_spi_ips_2_8_with_camera_ov3660": {(39, 38): {0x14, 0x20, 0x3C}},
        "waveshare_esp32_s3_touch_lcd_2": {(48, 47): {0x15, 0x6B}},
        "waveshare_esp32_s3_touch_lcd_1_54": {(42, 41): {0x18, 0x40}},
        "freenove_esp32s3_display": {(16, 15): {0x38}},
        "m5stack_cores3_se": {(12, 11): {0x34, 0x36, 0x38, 0x40, 0x51, 0x58}},
        "fri3d_2024": {(9, 18): {0x6B}},
        "fri3d_2026": {(9, 18): {0x15, 0x6A}},
    }

    def test_still_detected(self):
        for board, devices in self.BOARDS.items():
            with self.subTest(board=board):
                self.assertEqual(FakeHardware(devices).detect(), board)

    def test_matouch_with_its_floating_camera_line(self):
        # GPIO48 floats there and every address answers on it, so the MaTouch
        # has to be recognized before the LCD-2 is probed.
        hardware = FakeHardware({(39, 38): {0x5D}}, low=[48])
        self.assertEqual(
            hardware.detect(), "matouch_esp32_s3_spi_ips_2_8_with_camera_ov3660")

    def test_cores3_se_needs_both_chips(self):
        for address in (0x34, 0x58):
            with self.subTest(address=address):
                self.assertNotEqual(
                    FakeHardware({(12, 11): {address}}).detect(), "m5stack_cores3_se")

    def test_other_chips(self):
        self.assertEqual(
            FakeHardware({(7, 8): {0x5D}}).detect("ESP32P4"),
            "waveshare_esp32_p4_wifi6_touch_lcd_4_3")
        self.assertEqual(FakeHardware({(21, 22): {0x34}}).detect("ESP32"), "m5stack_core2")
        self.assertEqual(FakeHardware({(21, 22): {0x68}}).detect("ESP32"), "m5stack_fire")

    def test_no_extra_traffic_on_a_bus_without_the_device(self):
        # Extra transfers can confuse a camera on the bus.
        hardware = FakeHardware(WAVESHARE_3_5)
        hardware.detect()
        self.assertEqual(
            [a for bus, a in hardware.probed if bus == (39, 38)], [0x14, 0x5D])


if __name__ == "__main__":
    unittest.main()
