"""Display controls: brightness and backlight capability.

DisplayManager owns the user's brightness preference and the hardware backlight
backend. PowerManager applies temporary dim and off overrides through it.
"""

import logging
import time

logger = logging.getLogger(__name__)

SETTINGS_PREFS = "com.micropythonos.settings"
BRIGHTNESS_KEY = "display_brightness"

DEFAULT_BRIGHTNESS = 100
_PROBE_LEVEL_PERCENT = 30
_PROBE_TOLERANCE = 5
_PROBE_SETTLE_MS = 20


def _get_main_display():
    from . import ui
    return ui.main_display


class DisplayBackend:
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


class DisplayManager:
    # A board may assign a backend instance here before DisplayManager.init().
    backend = None

    _initialized = False
    _backend = None
    _brightness_control = False
    _brightness_levels = False
    _brightness = DEFAULT_BRIGHTNESS
    _power_brightness = None

    @staticmethod
    def init(backend=None):
        if backend is None:
            backend = DisplayManager.backend
        if backend is None:
            backend = DisplayBackend()
        DisplayManager._backend = backend
        DisplayManager._power_brightness = None
        DisplayManager._brightness = DisplayManager._read_brightness_pref()
        control, levels = DisplayManager._detect_backlight(backend)
        DisplayManager._brightness_control = control
        DisplayManager._brightness_levels = levels
        DisplayManager._initialized = True
        if control:
            DisplayManager._apply_backlight(DisplayManager._brightness)

    @staticmethod
    def has_brightness_control():
        return DisplayManager._brightness_control

    @staticmethod
    def has_brightness_levels():
        return DisplayManager._brightness_levels

    @staticmethod
    def get_brightness():
        if not DisplayManager._initialized:
            return DisplayManager._read_brightness_pref()
        return DisplayManager._brightness

    @staticmethod
    def set_brightness(percent, persist=True):
        try:
            value = int(percent)
        except (TypeError, ValueError):
            return
        if value < 0:
            value = 0
        elif value > 100:
            value = 100
        DisplayManager._brightness = value
        if persist:
            from .shared_preferences import SharedPreferences
            prefs = SharedPreferences(SETTINGS_PREFS)
            editor = prefs.edit()
            editor.put_int(BRIGHTNESS_KEY, value)
            editor.commit()
        if not DisplayManager._initialized:
            return
        from .power_manager import PowerManager
        if PowerManager.get_state() != PowerManager.STATE_ACTIVE:
            PowerManager.wake()
        elif DisplayManager._brightness_control and DisplayManager._power_brightness is None:
            DisplayManager._apply_backlight(value)

    @staticmethod
    def reload_settings():
        DisplayManager._brightness = DisplayManager._read_brightness_pref()
        if (DisplayManager._initialized and DisplayManager._brightness_control
                and DisplayManager._power_brightness is None):
            DisplayManager._apply_backlight(DisplayManager._brightness)

    @staticmethod
    def _read_brightness_pref():
        from .shared_preferences import SharedPreferences
        brightness = SharedPreferences(SETTINGS_PREFS).get_int(BRIGHTNESS_KEY, DEFAULT_BRIGHTNESS)
        if brightness < 0:
            brightness = 0
        elif brightness > 100:
            brightness = 100
        return brightness

    @staticmethod
    def _detect_backlight(backend):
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
            backend.set_backlight(_PROBE_LEVEL_PERCENT)
            time.sleep_ms(_PROBE_SETTLE_MS)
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
        if _PROBE_LEVEL_PERCENT - _PROBE_TOLERANCE <= probe <= _PROBE_LEVEL_PERCENT + _PROBE_TOLERANCE:
            return True, True
        if probe == 1 or probe is True:
            return True, False
        if probe != original:
            return True, True
        return False, False

    @staticmethod
    def _apply_backlight(percent):
        backend = DisplayManager._backend
        if backend is None:
            return
        try:
            backend.set_backlight(percent)
        except Exception as e:
            logger.warning("set_backlight failed: %s", e)

    @staticmethod
    def _set_power_brightness(percent):
        DisplayManager._power_brightness = percent
        if not DisplayManager._initialized or not DisplayManager._brightness_control:
            return
        if percent is None:
            DisplayManager._apply_backlight(DisplayManager._brightness)
        else:
            DisplayManager._apply_backlight(percent)
