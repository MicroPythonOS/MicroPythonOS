
import logging
import lvgl as lv

from mpos import Activity, AppearanceManager, AppManager, AudioManager, DisplayManager, InputManager, Intent, NumberFormat, PowerManager, SettingsActivity, TimeZone, USBManager
from mpos.i18n import LANGUAGES, app_name, available_languages
from mpos.notification_manager import DEFAULT_NOTIFICATION_SOUND, NOTIFICATION_SOUND_OPTIONS, NotificationManager
from mpos.ui import gesture_navigation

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


class AppearanceSettings(SettingsActivity):
    """Edit display preferences through the parent Settings instance."""

    def onCreate(self):
        intent = self.getIntent()
        intent.putExtra("settings", intent.extras["setting"]["settings"])
        super().onCreate()

    def onResume(self, screen):
        if hasattr(AppearanceManager, "refresh_system_font"):
            AppearanceManager.refresh_system_font(self.prefs)
        super().onResume(screen)
        # SettingActivity persists the mode before resuming the parent,
        # then applies the LVGL theme after the parent has resumed.
        dark = self.prefs.get_string("theme_light_dark", "light") == "dark"
        for row in self.settings:
            label = row.get("value_label")
            if label is not None:
                label.set_style_text_color(lv.color_hex(0xD4D4E0 if dark else 0x505568), 0)


class Settings(SettingsActivity):

    """Override getIntent to provide prefs and settings via Intent extras"""
    def getIntent(self):
        intent = self._main_intent()
        # Include the font control on builds that provide it. Move the
        # existing row intact so its choices and callbacks stay in sync.
        rows = intent.extras["settings"]
        for row in rows:
            if row["key"] == "system_font_size":
                appearance = next(item for item in rows if item["key"] == "appearance")
                appearance["settings"].append(row)
                appearance["placeholder"] = "Mode, theme and font size"
                rows.remove(row)
                break
        return intent

    def _appearance_settings(self):
        theme_colors = [
            ("Amethyst", "9966cc"),
            ("Aqua Blue", "00ffff"),
            ("Bitcoin Orange", AppearanceManager.DEFAULT_PRIMARY_COLOR),
            ("Burnt Orange", "cc5500"),
            ("Charcoal Gray", "36454f"),
            ("Coral Red", "ff7f50"),
            ("Crimson", "dc143c"),
            ("Dark Slate", "2f4f4f"),
            ("Emerald", "50c878"),
            ("Forest Green", "228b22"),
            ("Goldenrod", "daa520"),
            ("Indigo", "4b0082"),
            ("Lightning Piggy", AppearanceManager.LIGHTNING_PIGGY_PINK),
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
        return [
            {"title": "Mode", "key": "theme_light_dark", "ui": "radiobuttons",
             "ui_options": [("Light", "light"), ("Dark", "dark")], "default_value": "light",
             "changed_callback": self.theme_changed},
            {"title": "Theme", "key": "theme_primary_color", "ui": "dropdown",
             "ui_options": theme_colors, "show_option_values": False,
             "default_value": AppearanceManager.DEFAULT_PRIMARY_COLOR,
             "changed_callback": self.theme_changed},
        ]

    def _main_intent(self):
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
                "title": "Appearance",
                "key": "appearance",
                "ui": "activity",
                "activity_class": AppearanceSettings,
                "placeholder": "Mode and theme",
                "settings": self._appearance_settings(),
            },
            {
                "title": "Audio",
                "key": "audio_settings",
                "ui": "activity",
                "activity_class": LaunchAudioSettings,
                "placeholder": "Input/output devices",
            },
            # Basic settings, alphabetically:
            {
                "title": "Back swipe distance",
                "key": gesture_navigation.BACK_SWIPE_KEY,
                "ui": "radiobuttons",
                "ui_options": [(value + "% of screen width", value) for value in gesture_navigation.BACK_SWIPE_PERCENTAGES],
                "default_value": gesture_navigation.DEFAULT_BACK_SWIPE_PERCENT,
                "changed_callback": gesture_navigation.set_back_swipe_percent,
            },
            {"title": "Display Brightness", "key": "display_brightness", "ui": "slider", "min": 5, "max": 100, "default_value": 100, "changed_callback": DisplayManager.set_brightness, "should_show": DisplayManager.has_brightness_levels()},
            {"title": "Haptic feedback", "key": "haptic_feedback", "ui": "radiobuttons", "ui_options":  [("On", "on"), ("Off", "off")], "default_value": "off", "should_show": InputManager.has_haptic_feedback()},
            {"title": "Notification", "key": "notification_sound", "ui": "radiobuttons", "ui_options": NOTIFICATION_SOUND_OPTIONS, "default_value": DEFAULT_NOTIFICATION_SOUND, "selected_callback": NotificationManager.preview_sound},
            {"title": "Screen Dim", "key": "screen_dim_timeout", "ui": "dropdown", "ui_options": [("Never", "0"), ("5 seconds", "5000"), ("10 seconds", "10000"), ("30 seconds", "30000")], "default_value": "30000", "changed_callback": lambda *args: PowerManager.reload_settings(), "should_show": DisplayManager.has_brightness_levels()},
            {"title": "Screen Off", "key": "screen_off_timeout", "ui": "dropdown", "ui_options": [("Never", "0"), ("15 seconds", "15000"), ("30 seconds", "30000"), ("1 minute", "60000"), ("2 minutes", "120000"), ("5 minutes", "300000")], "default_value": "60000", "changed_callback": lambda *args: PowerManager.reload_settings(), "should_show": DisplayManager.has_brightness_control()},
            {"title": "Startup sound", "key": "startup_sound", "ui": "radiobuttons", "ui_options":  [("On", "on"), ("Off", "off")], "default_value": "on", "should_show": AudioManager.find_output_by_kind("buzzer")},
            {"title": "Timezone", "key": "timezone", "ui": "dropdown", "ui_options": [(tz, tz) for tz in TimeZone.get_timezones()], "changed_callback": lambda *args: TimeZone.refresh_timezone_preference()},
            {"title": "Wake Sources", "key": PowerManager.WAKE_SOURCES_KEY, "ui": "checkboxes", "ui_options": PowerManager.get_available_wake_sources(), "locked_ui_options": [("Power reset", "power_reset")], "note": "The reset button always restarts the device.", "default_value": PowerManager.default_wake_sources_pref(), "changed_callback": lambda *args: PowerManager.reload_settings(), "should_show": bool(PowerManager.get_available_wake_sources())},
            {"title": "Number Format", "key": "number_format", "ui": "dropdown", "ui_options": NumberFormat.get_format_options(), "changed_callback": lambda *args: NumberFormat.refresh_preference(), "default_value": "comma_dot"},
            {
                "title": "Advanced",
                "key": "advanced",
                "ui": "activity",
                "activity_class": AdvancedSettings,
                "placeholder": "Startup, sensors, recovery and storage",
                "settings": self._advanced_settings(),
            },
            # This is currently only in the drawer but would make sense to have it here for completeness:
            #{"title": "Display Brightness", "key": "display_brightness", "placeholder": "A value from 0 to 100."},
            # Maybe also add font size (but ideally then all fonts should scale up/down)
            ])
        return intent

    def _advanced_settings(self):
        return [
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
        ]

    def startSettingActivity(self, setting):
        if setting["key"] == "language":
            setting = setting.copy()
            setting["ui_options"] = available_languages()
        super().startSettingActivity(setting)

    # Change handlers:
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


class AdvancedSettings(SettingsActivity):
    def onCreate(self):
        intent = self.getIntent()
        intent.putExtra("settings", intent.extras["setting"]["settings"])
        super().onCreate()
