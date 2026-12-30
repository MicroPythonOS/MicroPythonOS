import sys
import unittest

import lvgl as lv

from mpos import AppManager, DeviceInfo
from mpos import power_manager
from mpos.testing.mocks import create_mock_module
from mpos.ui import topmenu

BOARD = "power_button_test_board"
BOARD_MODULE = "mpos.board." + BOARD


class FakeLogger:

    def __init__(self):
        self.warnings = []

    def debug(self, msg, *args):
        pass

    def warning(self, msg, *args):
        self.warnings.append(msg % args if args else msg)


class TestDrawerPowerButton(unittest.TestCase):

    def setUp(self):
        self.calls = []
        self.hardware_id = DeviceInfo.hardware_id
        self.logger = power_manager.logger
        self.modules = {name: sys.modules.get(name) for name in ("sys", "machine", BOARD_MODULE)}
        DeviceInfo.set_hardware_id(BOARD)
        power_manager.logger = FakeLogger()

    def tearDown(self):
        self._restore_modules()
        power_manager.logger = self.logger
        DeviceInfo.set_hardware_id(self.hardware_id)
        AppManager.restart_launcher()

    def _restore_modules(self):
        for name, module in self.modules.items():
            if module is not None:
                sys.modules[name] = module
            elif name in sys.modules:
                del sys.modules[name]

    def _press_power(self, board_module=None):
        if board_module is not None:
            sys.modules[BOARD_MODULE] = board_module
        sys.modules["machine"] = create_mock_module(
            "machine", deepsleep=lambda: self.calls.append("deepsleep"))
        sys.modules["sys"] = create_mock_module("sys", platform="esp32", modules=sys.modules)
        try:
            self._power_button().send_event(lv.EVENT.CLICKED, None)
        finally:
            self._restore_modules()

    def _power_button(self):
        for widget in topmenu._drawer_focusables:
            if widget.get_child_count():
                label = widget.get_child(0)
                if isinstance(label, lv.label) and label.get_text() == lv.SYMBOL.POWER:
                    return widget
        self.fail("no power button in the drawer")

    def test_board_hook_runs_before_deep_sleep(self):
        self._press_power(create_mock_module(
            BOARD_MODULE, power_off=lambda: self.calls.append("power_off")))
        self.assertEqual(self.calls, ["power_off", "deepsleep"])
        self.assertEqual(power_manager.logger.warnings, [])

    def test_sleeps_and_warns_when_the_board_hook_fails(self):
        def power_off():
            raise OSError("no answer from the power chip")

        self._press_power(create_mock_module(BOARD_MODULE, power_off=power_off))
        self.assertEqual(self.calls, ["deepsleep"])
        self.assertEqual(len(power_manager.logger.warnings), 1)
        self.assertIn("no answer from the power chip", power_manager.logger.warnings[0])

    def test_sleeps_when_the_board_has_no_hook(self):
        self._press_power(create_mock_module(BOARD_MODULE))
        self.assertEqual(self.calls, ["deepsleep"])
        self.assertEqual(power_manager.logger.warnings, [])

    def test_verified_pmu_off_skips_deepsleep(self):
        saved_backend = power_manager.PowerManager._backend
        power_manager.PowerManager._backend = None
        try:
            self._press_power(create_mock_module(
                BOARD_MODULE,
                power_off=lambda: self.calls.append("power_off"),
                can_pmu_off=True,
                can_wake_after_pmu_off=True,
            ))
        finally:
            power_manager.PowerManager._backend = saved_backend
        self.assertEqual(self.calls, ["power_off"])

    def test_unverified_pmu_wake_still_deepsleeps(self):
        saved_backend = power_manager.PowerManager._backend
        power_manager.PowerManager._backend = None
        try:
            self._press_power(create_mock_module(
                BOARD_MODULE,
                power_off=lambda: self.calls.append("power_off"),
                can_pmu_off=True,
                can_wake_after_pmu_off=False,
            ))
        finally:
            power_manager.PowerManager._backend = saved_backend
        self.assertEqual(self.calls, ["power_off", "deepsleep"])

    def test_sleeps_when_there_is_no_board_module(self):
        self._press_power()
        self.assertEqual(self.calls, ["deepsleep"])
        self.assertEqual(power_manager.logger.warnings, [])

    def _run_suspend(self, duration_ms):
        calls = []

        class Backend:
            def prepare_suspend(self):
                calls.append("prepare")

        saved_backend = power_manager.PowerManager._backend
        saved_machine = sys.modules.get("machine")
        saved_sys = sys.modules.get("sys")
        power_manager.PowerManager._backend = Backend()
        sys.modules["machine"] = create_mock_module(
            "machine", deepsleep=lambda *args: calls.append(("deepsleep",) + args))
        sys.modules["sys"] = create_mock_module("sys", platform="esp32", modules=sys.modules)
        try:
            power_manager.PowerManager.suspend(duration_ms)
        finally:
            power_manager.PowerManager._backend = saved_backend
            if saved_machine is not None:
                sys.modules["machine"] = saved_machine
            else:
                sys.modules.pop("machine", None)
            if saved_sys is not None:
                sys.modules["sys"] = saved_sys
            else:
                sys.modules.pop("sys", None)
        return calls

    def test_suspend_prepares_wake_sources_and_sleeps_for_duration(self):
        self.assertEqual(self._run_suspend(5000), ["prepare", ("deepsleep", 5000)])
        self.assertEqual(self._run_suspend(None), ["prepare", ("deepsleep",)])

    def test_deep_sleep_until_uses_remaining_seconds(self):
        from mpos import time as mpos_time
        saved_epoch = mpos_time.epoch_seconds
        mpos_time.epoch_seconds = lambda: 1000
        try:
            calls = self._run_suspend_to_deep_sleep(1010)
        finally:
            mpos_time.epoch_seconds = saved_epoch
        self.assertEqual(calls, ["prepare", ("deepsleep", 10000)])

    def _run_suspend_to_deep_sleep(self, until):
        calls = []

        class Backend:
            def prepare_suspend(self):
                calls.append("prepare")

        saved_backend = power_manager.PowerManager._backend
        saved_machine = sys.modules.get("machine")
        saved_sys = sys.modules.get("sys")
        power_manager.PowerManager._backend = Backend()
        sys.modules["machine"] = create_mock_module(
            "machine", deepsleep=lambda *args: calls.append(("deepsleep",) + args))
        sys.modules["sys"] = create_mock_module("sys", platform="esp32", modules=sys.modules)
        try:
            power_manager.PowerManager.deep_sleep(until)
        finally:
            power_manager.PowerManager._backend = saved_backend
            if saved_machine is not None:
                sys.modules["machine"] = saved_machine
            else:
                sys.modules.pop("machine", None)
            if saved_sys is not None:
                sys.modules["sys"] = saved_sys
            else:
                sys.modules.pop("sys", None)
        return calls


if __name__ == "__main__":
    unittest.main()
