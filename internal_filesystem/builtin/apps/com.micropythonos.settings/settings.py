
import logging
import lvgl as lv

from mpos import Activity, AppearanceManager, AppManager, AudioManager, DisplayManager, InputManager, Intent, NumberFormat, PowerManager, SettingsActivity, TimeZone, USBManager
from mpos.i18n import LANGUAGES, app_name
from mpos.notification_manager import DEFAULT_NOTIFICATION_SOUND, NOTIFICATION_SOUND_OPTIONS, NotificationManager

logger = logging.getLogger(__name__)

from bootloader import ResetIntoBootloader
from calibrate_imu import CalibrateIMUActivity
from check_imu_calibration import CheckIMUCalibrationActivity

class LaunchWiFi(Activity):

    def onCreate(self):
        AppManager.start_app("com.micropythonos.settings.wifi")


class LaunchHotspot(Activity):

    def onCreate(self):
        AppManager.start_app("com.micropythonos.settings.hotspot")


class LaunchWebServer(Activity):

    def onCreate(self):
        AppManager.start_app("com.micropythonos.settings.webserver")


class LaunchAudioSettings(Activity):

    def onCreate(self):
        AppManager.start_app("com.micropythonos.settings.audio")


class Settings(SettingsActivity):

    """Override getIntent to provide prefs and settings via Intent extras"""
    setting_icons = {
        "wifi_settings": lv.SYMBOL.WIFI,
        "hotspot_settings": lv.SYMBOL.BARS,
        "webserver_settings": lv.SYMBOL.DRIVE,
        "audio_settings": lv.SYMBOL.VOLUME_MAX,
        "system_font_size": lv.SYMBOL.EDIT,
        "haptic_feedback": lv.SYMBOL.CALL,
        "theme_light_dark": lv.SYMBOL.EYE_OPEN,
        "notification_sound": lv.SYMBOL.BELL,
        "startup_sound": lv.SYMBOL.AUDIO,
        "theme_primary_color": lv.SYMBOL.TINT,
        "timezone": lv.SYMBOL.GPS,
        "number_format": lv.SYMBOL.LIST,
        "auto_start_app": lv.SYMBOL.PLAY,
        "check_imu_calibration": lv.SYMBOL.OK,
        "calibrate_imu": lv.SYMBOL.SETTINGS,
        "usb_host_mode": lv.SYMBOL.USB,
        "boot_mode": lv.SYMBOL.REFRESH,
        "format_internal_data_partition": lv.SYMBOL.TRASH,
        "format_sdcard_fat32": lv.SYMBOL.SD_CARD,
    }

    def getIntent(self):
        theme_colors = [
            ("Amethyst", "9966cc"),
            ("Aqua Blue", "00ffff"),
            ("Bitcoin Orange", "f0a010"),
            ("Burnt Orange", "cc5500"),
            ("Charcoal Gray", "36454f"),
            ("Coral Red", "ff7f50"),
            ("Crimson", "dc143c"),
            ("Dark Slate", "2f4f4f"),
            ("Emerald", "50c878"),
            ("Forest Green", "228b22"),
            ("Goldenrod", "daa520"),
            ("Indigo", "4b0082"),
            ("Lime", "00ff00"),
            ("Matrix Green", "03a062"),
            ("Midnight Blue", "191970"),
            ("Nostr Purple", "ff00ff"),
            ("Piggy Pink", "ff69b4"),
            ("Saddle Brown", "8b4513"),
            ("Sky Blue", "87ceeb"),
            ("Solarized Yellow", "b58900"),
            ("Teal", "008080"),
            ("Turquoise", "40e0d0"),
            ("Vivid Violet", "9f00ff")
        ]
        intent = Intent()
        from mpos import SharedPreferences
        intent.putExtra("prefs", SharedPreferences(self.appFullName))
        intent.putExtra("settings", [
            {
                "title": "Wi-Fi",
                "key": "wifi_settings",
                "ui": "activity",
                "activity_class": LaunchWiFi,
                "placeholder": "Scan and connect to Wi-Fi",
            },
            {
                "title": "Language",
                "key": "language",
                "ui": "radiobuttons",
                "ui_options": LANGUAGES,
                "default_value": "en",
            },
            {
                "title": "Hotspot",
                "key": "hotspot_settings",
                "ui": "activity",
                "activity_class": LaunchHotspot,
                "placeholder": "Standalone Wi-Fi access point",
            },
            {
                "title": "WebServer",
                "key": "webserver_settings",
                "ui": "activity",
                "activity_class": LaunchWebServer,
                "placeholder": "WebREPL, password, port etc",
            },
            {
                "title": "Audio",
                "key": "audio_settings",
                "ui": "activity",
                "activity_class": LaunchAudioSettings,
                "placeholder": "Input/output devices",
            },
            # Basic settings, alphabetically:
            {"title": "Display Brightness", "key": "display_brightness", "ui": "slider", "min": 5, "max": 100, "default_value": 100, "changed_callback": DisplayManager.set_brightness, "should_show": DisplayManager.has_brightness_levels()},
            {
                "title": "Font size", "key": "system_font_size", "ui": "radiobuttons",
                "ui_options": [("Small", "small"), ("Automatic", "auto"), ("Large", "large")],
                "default_value": "auto", "note": "Applies to Home, notifications and Settings.",
            },
            {"title": "Haptic feedback", "key": "haptic_feedback", "ui": "radiobuttons", "ui_options":  [("On", "on"), ("Off", "off")], "default_value": "off", "should_show": InputManager.has_haptic_feedback()},
            {"title": "Light/Dark Theme", "key": "theme_light_dark", "ui": "radiobuttons", "ui_options":  [("Light", "light"), ("Dark", "dark")], "changed_callback": self.theme_changed},
            {"title": "Notification", "key": "notification_sound", "ui": "radiobuttons", "ui_options": NOTIFICATION_SOUND_OPTIONS, "default_value": DEFAULT_NOTIFICATION_SOUND, "selected_callback": NotificationManager.preview_sound},
            {"title": "Screen Dim", "key": "screen_dim_timeout", "ui": "dropdown", "ui_options": [("Never", "0"), ("5 seconds", "5000"), ("10 seconds", "10000"), ("30 seconds", "30000")], "default_value": "30000", "changed_callback": lambda *args: PowerManager.reload_settings(), "should_show": DisplayManager.has_brightness_levels()},
            {"title": "Screen Off", "key": "screen_off_timeout", "ui": "dropdown", "ui_options": [("Never", "0"), ("15 seconds", "15000"), ("30 seconds", "30000"), ("1 minute", "60000"), ("2 minutes", "120000"), ("5 minutes", "300000")], "default_value": "60000", "changed_callback": lambda *args: PowerManager.reload_settings(), "should_show": DisplayManager.has_brightness_control()},
            {"title": "Startup sound", "key": "startup_sound", "ui": "radiobuttons", "ui_options":  [("On", "on"), ("Off", "off")], "default_value": "on", "should_show": AudioManager.find_output_by_kind("buzzer")},
            {"title": "Theme Color", "key": "theme_primary_color", "placeholder": "HTML hex color, like: EC048C", "ui": "dropdown", "ui_options": theme_colors, "changed_callback": self.theme_changed, "default_value": AppearanceManager.DEFAULT_PRIMARY_COLOR},
            {"title": "Timezone", "key": "timezone", "ui": "dropdown", "ui_options": [(tz, tz) for tz in TimeZone.get_timezones()], "changed_callback": lambda *args: TimeZone.refresh_timezone_preference()},
            {"title": "Wake Sources", "key": PowerManager.WAKE_SOURCES_KEY, "ui": "checkboxes", "ui_options": PowerManager.get_available_wake_sources(), "default_value": PowerManager.default_wake_sources_pref(), "changed_callback": lambda *args: PowerManager.reload_settings(), "should_show": bool(PowerManager.get_available_wake_sources())},
            {"title": "Number Format", "key": "number_format", "ui": "dropdown", "ui_options": NumberFormat.get_format_options(), "changed_callback": lambda *args: NumberFormat.refresh_preference(), "default_value": "comma_dot"},
            # Advanced settings, alphabetically:
            # `allow_deselect=True` because saving an empty string here is
            # meaningful: it means "boot straight to the launcher, don't
            # autostart anything". The user needs to be able to reach that
            # state by tapping the currently-selected app to un-select it.
            {"title": "Auto Start App", "key": "auto_start_app", "ui": "radiobuttons", "ui_options":  [(app_name(app), app.fullname) for app in AppManager.get_app_list()], "allow_deselect": True},
            {"title": "Check IMU Calibration", "key": "check_imu_calibration", "ui": "activity", "activity_class": CheckIMUCalibrationActivity},
            {"title": "Calibrate IMU", "key": "calibrate_imu", "ui": "activity", "activity_class": CalibrateIMUActivity},
            # USB host mode is expert-grade: activating kills USB-CDC (the
            # console on no-UART boards) until deactivated. Persisted by the
            # framework into the same key USBManager boots from, so the row
            # always shows the truth; the callback only switches modes.
            {"title": "USB Host Mode", "key": "usb_host_mode", "ui": "radiobuttons", "ui_options": [("On", "on"), ("On until reboot", "once"), ("Off", "off")], "note": "Allows connecting a USB keyboard, mouse or display adapter using a USB OTG cable. Stops debug REPL on USB-CDC, but WebREPL and TTL UART remain.", "default_value": "off", "changed_callback": self.usb_host_mode_changed, "should_show": USBManager.is_available()},
            # Expert settings, alphabetically
            {"title": "Restart to Bootloader", "key": "boot_mode", "dont_persist": True, "ui": "radiobuttons", "ui_options":  [("Normal", "normal"), ("Bootloader", "bootloader")], "changed_callback": self.reset_into_bootloader},
            {"title": "Format internal data partition", "key": "format_internal_data_partition", "dont_persist": True, "ui": "radiobuttons", "ui_options":  [("No, do not format", "no"), ("Yes, erase all settings, files and non-builtin apps", "yes")], "changed_callback": self.format_internal_data_partition},
            {"title": "Format sdcard FAT32", "key": "format_sdcard_fat32", "dont_persist": True, "ui": "radiobuttons", "ui_options":  [("No, do not format", "no"), ("Yes, format sdcard as FAT32", "yes")], "changed_callback": self.format_sdcard_fat32},
            # Maybe also add font size (but ideally then all fonts should scale up/down)
            ])
        return intent

    # Change handlers:
    def onResume(self, screen):
        AppearanceManager.refresh_system_font(self.prefs)
        super().onResume(screen)

    def usb_host_mode_changed(self, new_value):
        # Persistence is handled by the framework (same key USBManager
        # boots from); here we only switch modes, never persisting. The
        # framework stores first, so a failed activation still persists
        # the intent and retries next boot (BOOTSEL escapes if needed).
        if new_value == "off":
            if not USBManager.deactivate(persist=False):
                logger.error("USB host mode deactivation failed")
        elif not USBManager.activate(persist=False):
            logger.error("USB host mode activation failed")

    def reset_into_bootloader(self, new_value):
        if new_value != "bootloader":
            return
        intent = Intent(activity_class=ResetIntoBootloader)
        self.startActivity(intent)

    def format_internal_data_partition(self, new_value):
        if new_value != "yes":
            return # user picked "no" - abort
        # Inspired by lvgl_micropython/lib/micropython/ports/esp32/modules/inisetup.py
        # Note: it would be nice to create a "FormatInternalDataPartition" activity with some progress or confirmation
        try:
            import vfs
            from flashbdev import bdev
        except Exception as e:
            logger.error("could not format internal data partition: %s", e)
            return
        if bdev.info()[4] == "vfs":
            if __debug__: logger.debug("formatting %s as LittleFS2", bdev)
            vfs.VfsLfs2.mkfs(bdev, readsize=256, progsize=256)
            fs = vfs.VfsLfs2(bdev, readsize=256, progsize=256)
        elif bdev.info()[4] == "ffat":
            if __debug__: logger.debug("formatting %s as FAT", bdev)
            vfs.VfsFat.mkfs(bdev)
            fs = vfs.VfsFat(bdev)
        if __debug__: logger.debug("mounting %s at /", fs)
        vfs.mount(fs, "/")
        if __debug__: logger.debug("done formatting, remounting /builtin")
        try:
            import freezefs_mount_builtin   # noqa E401
        except Exception as e:
            logger.warning("could not import/run freezefs_mount_builtin: %s", e)
        if __debug__: logger.debug("done mounting, refreshing apps")
        AppManager.refresh_apps()

    def format_sdcard_fat32(self, new_value):
        if new_value != "yes":
            return
        from mpos import SDCardManager
        SDCardManager.format()
        SDCardManager.mount()

    def theme_changed(self, new_value):
        from mpos import AppearanceManager
        AppearanceManager.init(self.prefs)
