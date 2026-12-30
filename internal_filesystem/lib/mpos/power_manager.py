"""Display power state and idle policy.

PowerManager owns dimming, turning the screen off, wake locks and the power-off
path. Brightness and hardware backlight control live in DisplayManager;
PowerManager applies temporary dim and off brightness overrides through it.
"""

import logging

from .display_manager import DisplayManager

logger = logging.getLogger(__name__)

SETTINGS_PREFS = "com.micropythonos.settings"
DIM_TIMEOUT_KEY = "screen_dim_timeout"
OFF_TIMEOUT_KEY = "screen_off_timeout"

DEFAULT_DIM_TIMEOUT_MS = 30000
DEFAULT_OFF_TIMEOUT_MS = 60000
DIM_LEVEL_PERCENT = 30


def _get_main_display():
    from . import ui
    return ui.main_display


class PowerBackend:
    """Default power backend."""

    def power_off(self):
        import sys
        from .device_info import DeviceInfo
        board_mod = sys.modules.get("mpos.board." + DeviceInfo.get_hardware_id())
        if board_mod is not None and hasattr(board_mod, "power_off"):
            board_mod.power_off()

    def is_charging(self):
        return None

    def is_usb_present(self):
        return None

    def can_pmu_off(self):
        return False

    def can_wake_after_pmu_off(self):
        return False


class PowerManager:
    STATE_ACTIVE = 0
    STATE_DIM = 1
    STATE_OFF = 2

    # A board may assign a backend instance here before PowerManager.init().
    backend = None

    _initialized = False
    _backend = None
    _state = STATE_ACTIVE
    _dim_timeout_ms = DEFAULT_DIM_TIMEOUT_MS
    _off_timeout_ms = DEFAULT_OFF_TIMEOUT_MS
    _wake_locks = set()
    _overlay_shown = False
    _last_idle_ms = None
    _policy_running = False

    @staticmethod
    def init(backend=None):
        if PowerManager._overlay_shown:
            PowerManager._hide_overlay()
        if backend is None:
            backend = PowerManager.backend
        if backend is None:
            backend = PowerBackend()
        PowerManager._backend = backend
        PowerManager._state = PowerManager.STATE_ACTIVE
        PowerManager._wake_locks = set()
        PowerManager._overlay_shown = False
        PowerManager._last_idle_ms = None
        PowerManager._policy_running = False
        PowerManager._initialized = True
        if DisplayManager._power_brightness is not None:
            DisplayManager._set_power_brightness(None)
        PowerManager._load_settings()

    @staticmethod
    def start_policy():
        if PowerManager._policy_running or not DisplayManager.has_brightness_control():
            return
        PowerManager._policy_running = True
        from .task_manager import TaskManager
        TaskManager.create_supervised_task(PowerManager._policy_loop)

    @staticmethod
    async def _policy_loop():
        from .task_manager import TaskManager
        while True:
            PowerManager._tick()
            await TaskManager.sleep(1)

    @staticmethod
    def reload_settings():
        PowerManager._load_settings()
        if PowerManager._initialized and PowerManager._state != PowerManager.STATE_ACTIVE:
            PowerManager.wake()

    @staticmethod
    def _load_settings():
        from .shared_preferences import SharedPreferences
        prefs = SharedPreferences(SETTINGS_PREFS)
        dim = prefs.get_int(DIM_TIMEOUT_KEY, DEFAULT_DIM_TIMEOUT_MS)
        off = prefs.get_int(OFF_TIMEOUT_KEY, DEFAULT_OFF_TIMEOUT_MS)
        if dim < 0:
            dim = 0
        if off < 0:
            off = 0
        if dim and off and dim >= off:
            dim = 0
        PowerManager._dim_timeout_ms = dim
        PowerManager._off_timeout_ms = off

    @staticmethod
    def get_state():
        return PowerManager._state

    @staticmethod
    def get_dim_timeout():
        return PowerManager._dim_timeout_ms

    @staticmethod
    def get_off_timeout():
        return PowerManager._off_timeout_ms

    @staticmethod
    def _dim_brightness():
        user = DisplayManager.get_brightness()
        dimmed = user * DIM_LEVEL_PERCENT // 100
        if user > 0 and dimmed < 1:
            dimmed = 1
        return dimmed

    @staticmethod
    def _trigger_activity():
        backend = PowerManager._backend
        trigger = getattr(backend, "trigger_activity", None)
        if callable(trigger):
            try:
                trigger()
                return
            except Exception:
                pass
        display = _get_main_display()
        trigger = getattr(display, "trigger_activity", None)
        if callable(trigger):
            try:
                trigger()
            except Exception:
                pass

    @staticmethod
    def _read_inactive_time():
        backend = PowerManager._backend
        getter = getattr(backend, "get_inactive_time", None)
        if callable(getter):
            try:
                return getter()
            except Exception:
                pass
        display = _get_main_display()
        getter = getattr(display, "get_inactive_time", None)
        if callable(getter):
            try:
                return getter()
            except Exception:
                pass
        return None

    @staticmethod
    def _show_overlay():
        if PowerManager._overlay_shown:
            return
        try:
            from .ui import screen_off_overlay
            if screen_off_overlay.show():
                PowerManager._overlay_shown = True
        except Exception as e:
            logger.warning("could not show wake overlay: %s", e)

    @staticmethod
    def _hide_overlay():
        if not PowerManager._overlay_shown:
            return
        PowerManager._overlay_shown = False
        try:
            from .ui import screen_off_overlay
            screen_off_overlay.hide()
        except Exception as e:
            logger.warning("could not hide wake overlay: %s", e)

    @staticmethod
    def wake():
        if PowerManager._state != PowerManager.STATE_ACTIVE:
            PowerManager._state = PowerManager.STATE_ACTIVE
            DisplayManager._set_power_brightness(None)
        if PowerManager._overlay_shown:
            PowerManager._hide_overlay()
        if DisplayManager.has_brightness_control():
            PowerManager._trigger_activity()
        PowerManager._last_idle_ms = 0

    @staticmethod
    def dim():
        if not DisplayManager.has_brightness_control():
            return
        if not DisplayManager.has_brightness_levels():
            PowerManager.sleep_now()
            return
        if PowerManager._overlay_shown:
            PowerManager._hide_overlay()
        PowerManager._state = PowerManager.STATE_DIM
        DisplayManager._set_power_brightness(PowerManager._dim_brightness())

    @staticmethod
    def _enter_off():
        PowerManager._state = PowerManager.STATE_OFF
        DisplayManager._set_power_brightness(0)
        PowerManager._show_overlay()

    @staticmethod
    def sleep_now():
        if not DisplayManager.has_brightness_control():
            return
        PowerManager._last_idle_ms = PowerManager._read_inactive_time()
        PowerManager._enter_off()

    @staticmethod
    def notify_user_activity():
        if not DisplayManager.has_brightness_control():
            return
        if PowerManager._state != PowerManager.STATE_ACTIVE:
            PowerManager.wake()
        else:
            PowerManager._trigger_activity()

    @staticmethod
    def acquire_wake_lock(owner):
        if owner in PowerManager._wake_locks:
            return
        PowerManager._wake_locks.add(owner)
        if PowerManager._initialized and PowerManager._state != PowerManager.STATE_ACTIVE:
            PowerManager.wake()

    @staticmethod
    def release_wake_lock(owner):
        if owner not in PowerManager._wake_locks:
            return
        PowerManager._wake_locks.remove(owner)
        if (not PowerManager._wake_locks
                and PowerManager._state == PowerManager.STATE_ACTIVE
                and DisplayManager.has_brightness_control()):
            PowerManager._trigger_activity()

    @staticmethod
    def has_wake_lock():
        return bool(PowerManager._wake_locks)

    @staticmethod
    def _tick(idle_ms=None):
        if not DisplayManager.has_brightness_control():
            return
        if PowerManager._wake_locks:
            if PowerManager._state != PowerManager.STATE_ACTIVE:
                PowerManager.wake()
            return
        if idle_ms is None:
            idle_ms = PowerManager._read_inactive_time()
        if idle_ms is None:
            return
        state = PowerManager._state
        if state == PowerManager.STATE_OFF:
            if PowerManager._last_idle_ms is not None and idle_ms < PowerManager._last_idle_ms:
                PowerManager.wake()
                PowerManager._last_idle_ms = idle_ms
                return
            PowerManager._last_idle_ms = idle_ms
            return
        if state == PowerManager.STATE_DIM:
            if PowerManager._last_idle_ms is not None and idle_ms < PowerManager._last_idle_ms:
                PowerManager.wake()
                PowerManager._last_idle_ms = idle_ms
                return
            if PowerManager._off_timeout_ms and idle_ms >= PowerManager._off_timeout_ms:
                PowerManager._last_idle_ms = idle_ms
                PowerManager._enter_off()
                return
            PowerManager._last_idle_ms = idle_ms
            return
        PowerManager._last_idle_ms = idle_ms
        if PowerManager._off_timeout_ms and idle_ms >= PowerManager._off_timeout_ms:
            PowerManager._enter_off()
            return
        if (DisplayManager.has_brightness_levels() and PowerManager._dim_timeout_ms
                and idle_ms >= PowerManager._dim_timeout_ms):
            PowerManager._state = PowerManager.STATE_DIM
            DisplayManager._set_power_brightness(PowerManager._dim_brightness())

    @staticmethod
    def power_off():
        if __debug__:
            logger.debug("Power off action...")
        from .ui.view import remove_and_stop_current_activity
        remove_and_stop_current_activity()
        import sys
        if sys.platform == "esp32":
            backend = PowerManager._backend
            if backend is None:
                backend = PowerBackend()
            hook = getattr(backend, "power_off", None)
            if callable(hook):
                try:
                    hook()
                except Exception as e:
                    logger.warning("board power_off hook: %s", e)
            if __debug__:
                logger.debug("Entering deep sleep...")
            import machine
            machine.deepsleep()
        else:
            import lvgl as lv
            from .task_manager import TaskManager
            TaskManager.stop()
            lv.deinit()
            import os
            os.system("kill $PPID")
