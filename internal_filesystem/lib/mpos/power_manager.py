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

    def _board_module(self):
        import sys
        from .device_info import DeviceInfo
        return sys.modules.get("mpos.board." + DeviceInfo.get_hardware_id())

    def power_off(self):
        board_mod = self._board_module()
        if board_mod is not None and hasattr(board_mod, "power_off"):
            board_mod.power_off()

    def prepare_suspend(self):
        board_mod = self._board_module()
        if board_mod is not None and hasattr(board_mod, "prepare_suspend"):
            board_mod.prepare_suspend()

    def is_charging(self):
        from .battery_manager import BatteryManager
        try:
            return BatteryManager.is_charging()
        except Exception:
            return None

    def is_usb_present(self):
        from .battery_manager import BatteryManager
        try:
            return BatteryManager.is_usb_present()
        except Exception:
            return None

    def can_pmu_off(self):
        board_mod = self._board_module()
        return bool(getattr(board_mod, "can_pmu_off", False))

    def can_wake_after_pmu_off(self):
        board_mod = self._board_module()
        return bool(getattr(board_mod, "can_wake_after_pmu_off", False))


class PowerManager:
    STATE_ACTIVE = 0
    STATE_DIM = 1
    STATE_OFF = 2

    EVENT_POWER_KEY_SHORT = "power_key_short"
    EVENT_POWER_KEY_LONG = "power_key_long"
    EVENT_CHARGER_INSERTED = "charger_inserted"
    EVENT_CHARGER_REMOVED = "charger_removed"
    EVENT_BATTERY_LOW = "battery_low"
    EVENT_SCREEN_OFF = "screen_off"
    EVENT_SCREEN_ON = "screen_on"

    WAKE_SOURCES_KEY = "wake_sources"
    WAKE_POWER_BUTTON = "power_button"
    WAKE_TOUCH = "touch"
    WAKE_WRIST_RAISE = "wrist_raise"

    WAKE_CAUSE_NONE = "none"
    WAKE_CAUSE_TIMER = "timer"
    WAKE_CAUSE_PIN = "pin"
    WAKE_CAUSE_TOUCH = "touch"
    WAKE_CAUSE_ULP = "ulp"
    WAKE_CAUSE_UNKNOWN = "unknown"

    LOW_BATTERY_THRESHOLD = 5
    LOW_BATTERY_NOTIFICATION_ID = "system.battery_low"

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
    _event_listeners = []
    _battery_low_notified = False
    _wake_sources = []
    _enabled_wake_sources = None
    _wrist_was_down = False
    _accel_sensor = None
    _accel_looked_up = False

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
        PowerManager._battery_low_notified = False
        PowerManager._wrist_was_down = False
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
            if (PowerManager._state == PowerManager.STATE_OFF
                    and PowerManager._wrist_raise_active()):
                await TaskManager.sleep(0.25)
            else:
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
        PowerManager._load_wake_sources(prefs)

    @staticmethod
    def _load_wake_sources(prefs=None):
        registered = set(sid for sid, _, _ in PowerManager._wake_sources)
        if not registered:
            PowerManager._enabled_wake_sources = set()
            return
        if prefs is None:
            from .shared_preferences import SharedPreferences
            prefs = SharedPreferences(SETTINGS_PREFS)
        raw = prefs.get_string(PowerManager.WAKE_SOURCES_KEY)
        if raw is None:
            PowerManager._enabled_wake_sources = set(
                sid for sid, _, default in PowerManager._wake_sources if default
            )
        else:
            PowerManager._enabled_wake_sources = set(
                tok.strip() for tok in str(raw).split(",") if tok.strip() in registered
            )

    @staticmethod
    def register_wake_source(source_id, label, default=True):
        PowerManager._wake_sources = [
            entry for entry in PowerManager._wake_sources if entry[0] != source_id
        ]
        PowerManager._wake_sources.append((source_id, label, bool(default)))
        if PowerManager._initialized:
            PowerManager._load_wake_sources()

    @staticmethod
    def clear_wake_sources():
        PowerManager._wake_sources = []
        PowerManager._enabled_wake_sources = set()

    @staticmethod
    def get_available_wake_sources():
        return sorted(
            ((label, source_id) for source_id, label, _ in PowerManager._wake_sources),
            key=lambda item: item[0],
        )

    @staticmethod
    def default_wake_sources_pref():
        defaults = sorted(
            ((label, source_id) for source_id, label, default in PowerManager._wake_sources if default),
            key=lambda item: item[0],
        )
        return ",".join(source_id for _, source_id in defaults)

    @staticmethod
    def get_enabled_wake_sources():
        if PowerManager._enabled_wake_sources is None:
            PowerManager._load_wake_sources()
        return set(PowerManager._enabled_wake_sources)

    @staticmethod
    def is_wake_source_enabled(source_id):
        registered = False
        for sid, _, _ in PowerManager._wake_sources:
            if sid == source_id:
                registered = True
                break
        if not registered:
            return True
        enabled = PowerManager.get_enabled_wake_sources()
        if source_id in enabled:
            return True
        if source_id != PowerManager.WAKE_TOUCH:
            return False
        has_touch = any(sid == PowerManager.WAKE_TOUCH for sid, _, _ in PowerManager._wake_sources)
        if not has_touch:
            return False
        return not (
            PowerManager.WAKE_TOUCH in enabled
            or PowerManager.WAKE_POWER_BUTTON in enabled
        )

    @staticmethod
    def _wrist_raise_active():
        for sid, _, _ in PowerManager._wake_sources:
            if sid == PowerManager.WAKE_WRIST_RAISE:
                return PowerManager.WAKE_WRIST_RAISE in PowerManager.get_enabled_wake_sources()
        return False

    @staticmethod
    def _read_accel():
        if not PowerManager._accel_looked_up:
            PowerManager._accel_looked_up = True
            try:
                from .sensor_manager import SensorManager
                if SensorManager.is_available():
                    PowerManager._accel_sensor = SensorManager.get_default_sensor(
                        SensorManager.TYPE_ACCELEROMETER
                    )
            except Exception:
                PowerManager._accel_sensor = None
        sensor = PowerManager._accel_sensor
        if sensor is None:
            return None
        try:
            from .sensor_manager import SensorManager
            return SensorManager.read_sensor(sensor)
        except Exception:
            return None

    @staticmethod
    def _check_wrist_raise(accel=None):
        if PowerManager._state != PowerManager.STATE_OFF:
            return False
        if not PowerManager._wrist_raise_active():
            return False
        if accel is None:
            accel = PowerManager._read_accel()
        if not accel or len(accel) < 3:
            return False
        ax, ay, az = accel[0], accel[1], accel[2]
        if abs(az) < 6.5 or abs(ax) > 6.5 or abs(ay) > 6.5:
            PowerManager._wrist_was_down = True
            return False
        if PowerManager._wrist_was_down and abs(az) >= 7.5 and abs(ax) <= 5.5 and abs(ay) <= 5.5:
            PowerManager._wrist_was_down = False
            PowerManager.wake()
            return True
        return False

    @staticmethod
    def woke_from_deep_sleep():
        import sys
        if sys.platform != "esp32":
            return False
        try:
            import machine
            return machine.reset_cause() == machine.DEEPSLEEP_RESET
        except Exception:
            return False

    @staticmethod
    def get_wake_cause():
        if not PowerManager.woke_from_deep_sleep():
            return PowerManager.WAKE_CAUSE_NONE
        try:
            import machine
            reason = machine.wake_reason()
            if reason == getattr(machine, "TIMER_WAKE", None):
                return PowerManager.WAKE_CAUSE_TIMER
            if reason in (
                getattr(machine, "EXT0_WAKE", None),
                getattr(machine, "EXT1_WAKE", None),
                getattr(machine, "PIN_WAKE", None),
            ):
                return PowerManager.WAKE_CAUSE_PIN
            if reason == getattr(machine, "TOUCHPAD_WAKE", None):
                return PowerManager.WAKE_CAUSE_TOUCH
            if reason == getattr(machine, "ULP_WAKE", None):
                return PowerManager.WAKE_CAUSE_ULP
        except Exception:
            pass
        return PowerManager.WAKE_CAUSE_UNKNOWN

    @staticmethod
    def is_time_valid():
        try:
            from .time_zone import TimeZone
            return bool(TimeZone.time_is_set())
        except Exception:
            return False

    @staticmethod
    def get_fast_wake_app(prefs=None):
        if not PowerManager.woke_from_deep_sleep():
            return None
        if prefs is None:
            from .shared_preferences import SharedPreferences
            prefs = SharedPreferences(SETTINGS_PREFS)
        app = prefs.get_string("auto_start_app", None)
        if not app or app == "com.micropythonos.howto":
            return None
        return app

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
    def add_event_listener(callback):
        if not callable(callback):
            raise TypeError("event listener must be callable")
        if callback not in PowerManager._event_listeners:
            PowerManager._event_listeners.append(callback)

    @staticmethod
    def remove_event_listener(callback):
        if callback in PowerManager._event_listeners:
            PowerManager._event_listeners.remove(callback)

    @staticmethod
    def _emit(name):
        if name == PowerManager.EVENT_BATTERY_LOW:
            PowerManager._handle_battery_low()
        for callback in list(PowerManager._event_listeners):
            try:
                callback(name)
            except Exception as e:
                logger.warning("PowerManager event listener failed for %s: %s", name, e)

    @staticmethod
    def _notify_screen_state(screen_on):
        try:
            from .ui.view import screen_stack
        except Exception:
            return
        if not screen_stack:
            return
        activity = screen_stack[-1][0]
        if activity is None:
            return
        callback = getattr(activity, "onScreenOn" if screen_on else "onScreenOff", None)
        if callable(callback):
            try:
                callback()
            except Exception as e:
                logger.warning("Activity screen state callback failed: %s", e)

    @staticmethod
    def _handle_battery_low():
        if PowerManager._battery_low_notified:
            return
        from .battery_manager import BatteryManager
        try:
            percent = BatteryManager.get_battery_percentage()
        except Exception:
            percent = None
        if percent is not None and percent > PowerManager.LOW_BATTERY_THRESHOLD:
            return
        icon = None
        try:
            import lvgl as lv
            icon = lv.SYMBOL.BATTERY_EMPTY
        except Exception:
            pass
        try:
            from .notification_manager import Notification, NotificationManager
            text = "Battery is at %d%% or less" % PowerManager.LOW_BATTERY_THRESHOLD
            if percent is not None:
                try:
                    text = "Battery at %d%%" % int(percent)
                except Exception:
                    pass
            NotificationManager.notify(
                Notification(
                    notification_id=PowerManager.LOW_BATTERY_NOTIFICATION_ID,
                    icon=icon,
                    title="Battery low",
                    text=text,
                    priority=Notification.PRIORITY_HIGH,
                    app_fullname="com.micropythonos.system",
                )
            )
            PowerManager._battery_low_notified = True
        except Exception as e:
            logger.warning("could not show low battery notification: %s", e)

    @staticmethod
    def _clear_low_battery_notification():
        if not PowerManager._battery_low_notified:
            return
        PowerManager._battery_low_notified = False
        try:
            from .notification_manager import NotificationManager
            NotificationManager.cancel(PowerManager.LOW_BATTERY_NOTIFICATION_ID)
        except Exception as e:
            logger.warning("could not clear low battery notification: %s", e)

    @staticmethod
    def _check_battery_recovery():
        if not PowerManager._battery_low_notified:
            return
        try:
            from .battery_manager import BatteryManager
            percent = BatteryManager.get_battery_percentage()
            if percent > PowerManager.LOW_BATTERY_THRESHOLD:
                PowerManager._clear_low_battery_notification()
        except Exception:
            pass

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
        was_off = PowerManager._state == PowerManager.STATE_OFF
        PowerManager._wrist_was_down = False
        if PowerManager._state != PowerManager.STATE_ACTIVE:
            PowerManager._state = PowerManager.STATE_ACTIVE
            DisplayManager._set_power_brightness(None)
        if PowerManager._overlay_shown:
            PowerManager._hide_overlay()
        if DisplayManager.has_brightness_control():
            PowerManager._trigger_activity()
        PowerManager._last_idle_ms = 0
        if was_off:
            PowerManager._notify_screen_state(True)
            PowerManager._emit(PowerManager.EVENT_SCREEN_ON)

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
        was_off = PowerManager._state == PowerManager.STATE_OFF
        PowerManager._wrist_was_down = False
        PowerManager._state = PowerManager.STATE_OFF
        DisplayManager._set_power_brightness(0)
        PowerManager._show_overlay()
        if not was_off:
            PowerManager._notify_screen_state(False)
            PowerManager._emit(PowerManager.EVENT_SCREEN_OFF)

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
        PowerManager._check_battery_recovery()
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
            if PowerManager._check_wrist_raise():
                PowerManager._last_idle_ms = idle_ms
                return
            if PowerManager._last_idle_ms is not None and idle_ms < PowerManager._last_idle_ms:
                if PowerManager.is_wake_source_enabled(PowerManager.WAKE_TOUCH):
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
    def suspend(duration_ms=None):
        if __debug__:
            logger.debug("Suspending...")
        import sys
        if sys.platform != "esp32":
            return
        from .ui.view import remove_and_stop_all_activities
        remove_and_stop_all_activities()
        backend = PowerManager._backend
        if backend is None:
            backend = PowerBackend()
        hook = getattr(backend, "prepare_suspend", None)
        if callable(hook):
            try:
                hook()
            except Exception as e:
                logger.warning("board prepare_suspend hook: %s", e)
        import machine
        if duration_ms is None:
            machine.deepsleep()
        else:
            duration_ms = int(duration_ms)
            if duration_ms < 1:
                duration_ms = 1
            machine.deepsleep(duration_ms)

    @staticmethod
    def deep_sleep(until=None):
        if until is None:
            PowerManager.suspend()
            return
        from . import time as mpos_time
        remaining = int(until - mpos_time.epoch_seconds())
        if remaining <= 0:
            return
        PowerManager.suspend(remaining * 1000)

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
            hook_ok = False
            if callable(hook):
                try:
                    hook()
                    hook_ok = True
                except Exception as e:
                    logger.warning("board power_off hook: %s", e)
            can_pmu_off = getattr(backend, "can_pmu_off", None)
            can_wake = getattr(backend, "can_wake_after_pmu_off", None)
            if (hook_ok and callable(can_pmu_off) and can_pmu_off()
                    and callable(can_wake) and can_wake()):
                if __debug__:
                    logger.debug("PMU power off handled by board hook.")
                return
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
