"""Host tests for closing the camera on the Waveshare ESP32-S3-Touch-LCD-3.5.

Run with: python3 tests/cpython_waveshare_3_5_camera.py"""

import ast
from pathlib import Path
import types
import unittest
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[1]
BOARD = ROOT / "internal_filesystem/lib/mpos/board/waveshare_esp32_s3_touch_lcd_3_5.py"


class CameraOffTests(unittest.TestCase):
    def setUp(self):
        self.events = events = []

        class Pin:
            IN = 0

            def __init__(self, number, mode=None, pull=-1):
                events.append(("pin", number, mode, pull))

        self.bus = types.SimpleNamespace(
            writeto_mem=lambda address, register, data, addrsize=8:
                events.append(("write", address, register, bytes(data), addrsize)))
        self.cam = types.SimpleNamespace(deinit=lambda: events.append(("deinit",)))
        self.tree = ast.parse(BOARD.read_text())
        function = next(
            node for node in self.tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "deinit_cam")
        namespace = {
            "logger": Mock(), "machine": types.SimpleNamespace(Pin=Pin), "i2c_bus": self.bus}
        exec(compile(ast.Module(body=[function], type_ignores=[]), str(BOARD), "exec"), namespace)
        self.deinit_cam = namespace["deinit_cam"]

    def clock_pin(self):
        call = next(
            node for node in ast.walk(self.tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Camera")
        return ast.literal_eval(next(k.value for k in call.keywords if k.arg == "xclk_pin"))

    def test_camera_is_powered_down_and_its_clock_stops(self):
        self.deinit_cam(self.cam)
        # The camera only listens while it has a clock.
        self.assertEqual(self.events, [
            ("deinit",),
            ("write", 0x3C, 0x3008, b"\x42", 16),
            ("pin", self.clock_pin(), 0, None),
        ])

    def test_clock_stops_when_the_camera_does_not_answer(self):
        def no_answer(*args, **kwargs):
            raise OSError(19)
        self.bus.writeto_mem = no_answer
        self.deinit_cam(self.cam)
        self.assertEqual(self.events[-1], ("pin", self.clock_pin(), 0, None))


if __name__ == "__main__":
    unittest.main()
