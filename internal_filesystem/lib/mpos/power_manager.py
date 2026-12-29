"""Display power state and idle policy.

One owner of the display's power state: user brightness, dim and off. Boards
can replace the backend to describe their own capabilities; by default the
brightness is driven through ``main_display``.
"""

import logging

logger = logging.getLogger(__name__)

SETTINGS_PREFS = "com.micropythonos.settings"
BRIGHTNESS_KEY = "display_brightness"
DIM_TIMEOUT_KEY = "screen_dim_timeout"
OFF_TIMEOUT_KEY = "screen_off_timeout"

DEFAULT_BRIGHTNESS = 100
DEFAULT_DIM_TIMEOUT_MS = 30000
DEFAULT_OFF_TIMEOUT_MS = 60000
DIM_LEVEL_PERCENT = 30
_PROBE_TOLERANCE = 5


def _get_main_display():
    from . import ui
    return ui.main_display


class PowerBackend:
    """Default display backend, delegating to ``main_display``."""

    def set_backlight(self, percent):
        display = _get_main_display()
        if display is not None:
            display.set_backlight(percent)

    def get_backlight(self):
        display = _get_main_display()
        if display is None:
            return -1
        getter = getattr(display, "get_backlight", None)
        if not callable(getter):
            return -1
        return getter()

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
    _display_control = False
    _levels = False
    _user_brightness = DEFAULT_BRIGHTNESS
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
        PowerManager._load_settings()
        display_control, levels = PowerManager._detect_display(backend)
        PowerManager._display_control = display_control
        PowerManager._levels = levels
        if display_control:
            PowerManager._apply_backlight(PowerManager._user_brightness)

    @staticmethod
    def start_policy():
        if PowerManager._policy_running or not PowerManager._display_control:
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
        brightness = prefs.get_int(BRIGHTNESS_KEY, DEFAULT_BRIGHTNESS)
        if brightness < 0:
            brightness = 0
        elif brightness > 100:
            brightness = 100
        PowerManager._user_brightness = brightness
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
    def _detect_display(backend):
        try:
            original = backend.get_backlight()
        except Exception:
            return False, False
        if original is None or original < 0:
            return False, False
        declared = None
        supports = getattr(backend, "supports_levels", None)
        if callable(supports):
            try:
                declared = supports()
            except Exception:
                declared = None
        probe = None
        try:
            backend.set_backlight(DIM_LEVEL_PERCENT)
            probe = backend.get_backlight()
        except Exception:
            probe = None
        finally:
            try:
                backend.set_backlight(original)
            except Exception:
                pass
        if probe is None or probe < 0:
            return False, False
        if declared is not None:
            return True, bool(declared)
        if DIM_LEVEL_PERCENT - _PROBE_TOLERANCE <= probe <= DIM_LEVEL_PERCENT + _PROBE_TOLERANCE:
            return True, True
        if probe == 1 or probe is True:
            return True, False
        if probe != original:
            return True, True
        return False, False

    @staticmethod
    def has_display_control():
        return PowerManager._display_control

    @staticmethod
    def has_levels():
        return PowerManager._levels

    @staticmethod
    def get_state():
        return PowerManager._state

    @staticmethod
    def get_user_brightness():
        if not PowerManager._initialized:
            from .shared_preferences import SharedPreferences
            return SharedPreferences(SETTINGS_PREFS).get_int(BRIGHTNESS_KEY, DEFAULT_BRIGHTNESS)
        return PowerManager._user_brightness

    @staticmethod
    def get_dim_timeout():
        return PowerManager._dim_timeout_ms

    @staticmethod
    def get_off_timeout():
        return PowerManager._off_timeout_ms

    @staticmethod
    def _apply_backlight(percent):
        backend = PowerManager._backend
        if backend is None:
            return
        try:
            backend.set_backlight(percent)
        except Exception as e:
            logger.warning("set_backlight failed: %s", e)

    @staticmethod
    def _dim_brightness():
        dimmed = PowerManager._user_brightness * DIM_LEVEL_PERCENT // 100
        if PowerManager._user_brightness > 0 and dimmed < 1:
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
    def set_user_brightness(percent, persist=True):
        try:
            value = int(percent)
        except (TypeError, ValueError):
            return
        if value < 0:
            value = 0
        elif value > 100:
            value = 100
        PowerManager._user_brightness = value
        if persist:
            from .shared_preferences import SharedPreferences
            prefs = SharedPreferences(SETTINGS_PREFS)
            editor = prefs.edit()
            editor.put_int(BRIGHTNESS_KEY, value)
            editor.commit()
        if not PowerManager._initialized:
            return
        if PowerManager._state != PowerManager.STATE_ACTIVE:
            PowerManager.wake()
        elif PowerManager._display_control:
            PowerManager._apply_backlight(value)

    @staticmethod
    def wake():
        if PowerManager._state != PowerManager.STATE_ACTIVE:
            PowerManager._state = PowerManager.STATE_ACTIVE
            if PowerManager._display_control:
                PowerManager._apply_backlight(PowerManager._user_brightness)
        if PowerManager._overlay_shown:
            PowerManager._hide_overlay()
        if PowerManager._display_control:
            PowerManager._trigger_activity()
        PowerManager._last_idle_ms = 0

    @staticmethod
    def dim():
        if not PowerManager._display_control:
            return
        if not PowerManager._levels:
            PowerManager.sleep_now()
            return
        if PowerManager._overlay_shown:
            PowerManager._hide_overlay()
        PowerManager._state = PowerManager.STATE_DIM
        PowerManager._apply_backlight(PowerManager._dim_brightness())

    @staticmethod
    def _enter_off():
        PowerManager._state = PowerManager.STATE_OFF
        PowerManager._apply_backlight(0)
        PowerManager._show_overlay()

    @staticmethod
    def sleep_now():
        if not PowerManager._display_control:
            return
        PowerManager._last_idle_ms = PowerManager._read_inactive_time()
        PowerManager._enter_off()

    @staticmethod
    def notify_user_activity():
        if not PowerManager._display_control:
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
                and PowerManager._display_control):
            PowerManager._trigger_activity()

    @staticmethod
    def has_wake_lock():
        return bool(PowerManager._wake_locks)

    @staticmethod
    def _tick(idle_ms=None):
        if not PowerManager._display_control:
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
        if (PowerManager._levels and PowerManager._dim_timeout_ms
                and idle_ms >= PowerManager._dim_timeout_ms):
            PowerManager._state = PowerManager.STATE_DIM
            PowerManager._apply_backlight(PowerManager._dim_brightness())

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
