# Core framework
from .log import setup as _setup_logging, logcat, clear as clear_log

# Everything the OS and its apps log goes to a RAM ring buffer; only errors
# reach the UART (see mpos/log.py). Reading the log is mpos.logcat().
_setup_logging()

from .app.app import App
from .app.activity import Activity
from .app.service import Service
from .content.intent import Intent
from .activity_navigator import ActivityNavigator, get_foreground_app

from .content.app_manager import AppManager
from .sdcard import SDCardManager
from .shared_preferences import SharedPreferences
from .net.connectivity_manager import ConnectivityManager
from .net.wifi_service import WifiService
from .audio.audiomanager import AudioManager
from .net.download_manager import DownloadManager
from .task_manager import TaskManager
from .camera_manager import CameraManager
from .sensor_manager import SensorManager
from .usb.usbmanager import USBManager
from .time_zone import TimeZone
from .number_format import NumberFormat
from .device_info import DeviceInfo
from .build_info import BuildInfo
from .lora_manager import LoRaManager
from .ir_manager import IRManager
from .gps_manager import GPSManager
from .device_manager import DeviceManager
from .lights import LightsManager

# Battery manager (imported early for UI dependencies)
from .battery_manager import BatteryManager
from .ble_manager import BLEManager, GattClient, GattServer, ScanResult
from .display_manager import DisplayManager
from .power_manager import PowerManager
from .webserver.webserver import WebServer
from .notification_manager import NotificationManager, Notification

# Common activities
from .app.activities.chooser import ChooserActivity
from .app.activities.view import ViewActivity
from .app.activities.share import ShareActivity

from .ui.input_activity import InputActivity
from .ui.setting_activity import SettingActivity
from .ui.settings_activity import SettingsActivity
from .ui.camera_activity import CameraActivity
from .ui.file_explorer_activity import FileExplorerActivity
from .ui.keyboard import MposKeyboard
from .ui.testing import (
    wait_for_render, capture_screenshot, save_screenshot_bmp, simulate_click, simulate_drag,
    get_widget_coords,
    find_label_with_text, verify_text_present, print_screen_labels, find_text_on_screen,
    click_button, click_label, click_keyboard_button, find_button_with_text,
    get_all_widgets_with_text, find_setting_value_label, get_setting_value_text,
    verify_setting_value_text, find_dropdown_widget, get_dropdown_options,
    find_dropdown_option_index, select_dropdown_option_by_text,
    get_all_children, simulate_long_press, wait_for_text, wait_for_widget, retry_action_until,
    wait_for_focus
)

# UI utility functions
from .ui.display_metrics import DisplayMetrics
from .ui.input_manager import InputManager
from .ui.multitouch import MultiTouchGesture
from .ui.native_input import TouchMonitor
from .ui.appearance_manager import AppearanceManager
from .ui.event import get_event_name, print_event
from .ui.view import setContentView, back_screen
from .ui.input_manager import InputManager
from .ui.topmenu import open_bar, close_bar, open_drawer, drawer_open

set_back_screen_disabled = InputManager.set_back_screen_disabled
is_back_screen_disabled = InputManager.is_back_screen_disabled
set_drawer_open_disabled = InputManager.set_drawer_open_disabled
is_drawer_open_disabled = InputManager.is_drawer_open_disabled
from .ui.focus import save_and_clear_current_focusgroup, add_focus_highlight, add_focus_border
from .ui.gesture_navigation import handle_back_swipe, handle_top_swipe
from .ui.widget_animator import WidgetAnimator
from .ui.font_manager import FontManager
from .ui import focus_direction

# Utility modules
from . import ui
from . import platform
from . import shared_preferences
from . import net
from . import content
from . import time
from . import sensor_manager
from . import camera_manager
from . import audio

__all__ = (
    # Core framework
    "App",
    "Activity",
    "Service",
    "logcat", "clear_log",
    "SDCardManager", "SharedPreferences",
    "ConnectivityManager", "DownloadManager", "WifiService", "AudioManager", "Intent",
    "ActivityNavigator", "AppManager", "TaskManager", "CameraManager", "BatteryManager", "DisplayManager", "PowerManager", "WebServer",
    "NotificationManager", "Notification",
    "LoRaManager", "IRManager", "GPSManager", "DeviceManager", "LightsManager",
    "BLEManager", "GattServer", "GattClient", "ScanResult",
    # Device and build info
    "DeviceInfo", "BuildInfo",
    # Common activities
    "ChooserActivity", "ViewActivity", "ShareActivity",
    "InputActivity", "SettingActivity", "SettingsActivity", "CameraActivity",
    "FileExplorerActivity",
    # UI components
    "MposKeyboard",
    # UI utility - DisplayMetrics, InputManager and AppearanceManager
    "DisplayMetrics",
    "InputManager",
    "MultiTouchGesture",
    "TouchMonitor",
    "AppearanceManager",
    "SensorManager",
    "USBManager",
    "get_event_name", "print_event",
    "setContentView", "back_screen",
    "set_back_screen_disabled", "is_back_screen_disabled",
    "open_bar", "close_bar", "open_drawer", "drawer_open",
    "set_drawer_open_disabled", "is_drawer_open_disabled",
    "save_and_clear_current_focusgroup", "add_focus_highlight", "add_focus_border",
    "handle_back_swipe", "handle_top_swipe",
    "get_foreground_app",
    "WidgetAnimator",
    "FontManager",
    "focus_direction",
    "NumberFormat",
    # Testing utilities
    "wait_for_render", "capture_screenshot", "save_screenshot_bmp", "simulate_click", "simulate_drag",
    "get_widget_coords",
    "find_label_with_text", "verify_text_present", "print_screen_labels", "find_text_on_screen",
    "click_button", "click_label", "click_keyboard_button", "find_button_with_text",
    "get_all_widgets_with_text", "find_setting_value_label", "get_setting_value_text",
    "verify_setting_value_text", "find_dropdown_widget", "get_dropdown_options",
    "find_dropdown_option_index", "select_dropdown_option_by_text",
    "get_all_children", "simulate_long_press", "wait_for_text", "wait_for_widget",
    "retry_action_until", "wait_for_focus",
    # Submodules
    "ui", "platform", "shared_preferences", "net", "content", "time", "sensor_manager",
    "camera_manager", "audio",
    # Timezone utilities
    "TimeZone"
)
