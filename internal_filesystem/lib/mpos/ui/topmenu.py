from ..i18n import tr
import gc
import logging
import lvgl as lv

import mpos.time
import mpos.shared_preferences
from ..audio.audiomanager import AudioManager
from ..battery_manager import BatteryManager
from ..display_manager import DisplayManager
from ..power_manager import PowerManager
from .display_metrics import DisplayMetrics
from .appearance_manager import AppearanceManager
from .input_manager import InputManager
from .widget_animator import SlidePanel
from .focus import add_focus_border
from .font_manager import FontManager
from mpos.content.app_manager import AppManager
from mpos.notification_manager import NotificationManager

logger = logging.getLogger(__name__)

CLOCK_UPDATE_INTERVAL = 1000 # 10 or even 1 ms doesn't seem to change the framerate but 100ms is enough
WIFI_ICON_UPDATE_INTERVAL = 1500
BATTERY_ICON_UPDATE_INTERVAL = 15000 # not too often, but not too short, otherwise it takes a while to appear
TEMPERATURE_UPDATE_INTERVAL = 2000
MEMFREE_UPDATE_INTERVAL = 5000 # not too frequent because there's a forced gc.collect() to give it a reliable value

BAR_ANIM_DURATION = 1000
DRAWER_ANIM_DURATION = 1000

scroll_start_y = None
_press_start_y = None
_press_start_x = None

# SlidePanel instances (created in create_notification_bar / create_drawer)
_bar_panel = None
_drawer_panel = None

# State variables (kept in sync with panel.is_open for external code)
drawer_open = False
bar_open = False
# Widgets:
notification_bar = None
time_label = None
notification_icon_label = None   # bell indicator in the top bar (label only – no image in the bar)
drawer_notifications_title = None
drawer_notifications_container = None
drawer = None

_notifications_listener_registered = False
_screen_timers = []


def _set_screen_timers_paused(paused):
    for timer in _screen_timers:
        try:
            if paused:
                timer.pause()
            else:
                timer.resume()
        except Exception:
            pass


def _on_screen_power_event(event):
    if event == PowerManager.EVENT_SCREEN_OFF:
        _set_screen_timers_paused(True)
    elif event == PowerManager.EVENT_SCREEN_ON:
        _set_screen_timers_paused(False)


PowerManager.add_event_listener(_on_screen_power_event)

_drawer_slider = None          # brightness slider; receives focus when the drawer opens
_volume_slider = None
_drawer_focusables = []        # widgets added to / removed from the focus group when drawer opens/closes
_bar_focusables = []           # widgets added to / removed from the focus group when bar opens/closes
_drawer_notif_focusables = []  # notification item_buttons; synced with focus group on every refresh
_pre_drawer_focused = None     # widget that had focus before the drawer was opened


def _register_focus_callbacks(widget):
    """
    Register focus/defocus visual-feedback callbacks on *widget*.
    Returns the widget for convenience.
    """
    add_focus_border(widget)
    return widget


def _add_focusables_to_group(focusables):
    group = lv.group_get_default()
    if group:
        for w in focusables:
            group.add_obj(w)


def _remove_focusables_from_group(focusables):
    group = lv.group_get_default()
    if not group or not focusables:
        return
    for w in focusables:
        if w is not None:
            try:
                lv.group_remove_obj(w)
            except Exception:
                pass


def _icon_is_image_path(icon):
    """Return True if icon is a string that should be loaded as an image file."""
    if not isinstance(icon, str):
        return False
    return "." in icon or icon.startswith("M:") or icon.startswith("/")


def _set_notification_icon(notification):
    """Update the bell indicator in the top notification bar (label widget only)."""
    if notification_icon_label is None:
        return
    if notification is None:
        notification_icon_label.add_flag(lv.obj.FLAG.HIDDEN)
    else:
        notification_icon_label.remove_flag(lv.obj.FLAG.HIDDEN)



def _notification_pressed(event, notification_id):
    close_drawer()
    NotificationManager.trigger(notification_id)


def _notification_image(card, source, size):
    image = lv.image(card)
    try:
        header = lv.image_header_t()
        image.decoder_get_info(source, header)
        if header.w and header.h:
            image.set_src(source)
            image.set_size(size, size)
            image.set_scale(max(1, round(size * 256 / max(header.w, header.h))))
            return image
    except Exception:
        pass
    image.delete()
    return None


def _notification_icon(card, notification, size):
    icon = notification.icon
    if isinstance(icon, str) and icon and not _icon_is_image_path(icon):
        symbol = icon
    else:
        if _icon_is_image_path(icon) or isinstance(icon, lv.image_dsc_t):
            image = _notification_image(card, icon, size)
            if image is not None:
                return image

        sender = notification.app_fullname
        if isinstance(sender, str) and sender:
            app = AppManager.get(sender)
            if app and app.icon_data:
                source = lv.image_dsc_t({"data_size": len(app.icon_data), "data": app.icon_data})
                image = _notification_image(card, source, size)
                if image is not None:
                    return image
        symbol = lv.SYMBOL.BELL

    font = FontManager.getFont(min(28, size * 2 // 3))
    label = lv.label(card)
    label.set_size(lv.SIZE_CONTENT, size)
    label.set_style_min_width(size, lv.PART.MAIN)
    label.set_style_text_align(lv.TEXT_ALIGN.CENTER, lv.PART.MAIN)
    label.set_style_text_font(font, lv.PART.MAIN)
    label.set_style_pad_top(max(0, (size - font.get_line_height()) // 2), lv.PART.MAIN)
    label.set_text(symbol)
    return label


def _build_drawer_notification_item(parent, notification):
    icon_size = max(24, min(64, DisplayMetrics.min_dimension() // 7))
    card = lv.obj(parent)
    card.set_width(lv.pct(100))
    card.set_height(lv.SIZE_CONTENT)
    card.set_style_min_height(DisplayMetrics.min_dimension() // 5, lv.PART.MAIN)
    card.remove_flag(lv.obj.FLAG.SCROLLABLE)
    card.set_style_radius(0, lv.PART.MAIN)
    card.set_style_border_width(0, lv.PART.MAIN)
    card.set_style_bg_color(lv.color_hex(0x000000), lv.PART.MAIN)
    card.set_style_bg_opa(lv.OPA._10, lv.PART.MAIN)
    padding = max(5, DisplayMetrics.min_dimension() // 40)
    card.set_style_pad_all(padding, lv.PART.MAIN)
    card.set_style_pad_column(padding, lv.PART.MAIN)
    card.set_layout(lv.LAYOUT.FLEX)
    card.set_flex_flow(lv.FLEX_FLOW.ROW)

    card.set_flex_align(lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.CENTER, lv.FLEX_ALIGN.CENTER)
    card.add_flag(lv.obj.FLAG.CLICKABLE)
    card.add_flag(lv.obj.FLAG.EVENT_BUBBLE)
    card.add_event_cb(
        lambda e, nid=notification.notification_id: _notification_pressed(e, nid),
        lv.EVENT.CLICKED,
        None,
    )
    _register_focus_callbacks(card)

    icon = _notification_icon(card, notification, icon_size)
    icon.add_flag(lv.obj.FLAG.EVENT_BUBBLE)
    icon.remove_flag(lv.obj.FLAG.SCROLLABLE)

    content_col = lv.obj(card)
    content_col.set_height(lv.SIZE_CONTENT)
    content_col.remove_flag(lv.obj.FLAG.SCROLLABLE)
    content_col.add_flag(lv.obj.FLAG.EVENT_BUBBLE)
    content_col.set_style_border_width(0, lv.PART.MAIN)
    content_col.set_style_bg_opa(lv.OPA.TRANSP, lv.PART.MAIN)
    content_col.set_style_pad_all(0, lv.PART.MAIN)
    content_col.set_style_pad_row(2, lv.PART.MAIN)
    content_col.set_layout(lv.LAYOUT.FLEX)
    content_col.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    #content_col.set_flex_align(lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.START)
    content_col.set_flex_grow(1)

    title_label = lv.label(content_col)
    title_label.set_text(notification.title)
    emoji_font = AppearanceManager.system_font(emoji=True)
    title_label.set_style_text_font(emoji_font, lv.PART.MAIN)
    title_label.set_long_mode(lv.label.LONG_MODE.WRAP)
    title_label.set_width(lv.pct(100))
    title_label.add_flag(lv.obj.FLAG.EVENT_BUBBLE)
    title_label.remove_flag(lv.obj.FLAG.SCROLLABLE)

    if notification.text:
        text_label = lv.label(content_col)
        text_label.set_style_text_font(emoji_font, lv.PART.MAIN)
        text_label.set_text(notification.text)
        text_label.set_long_mode(lv.label.LONG_MODE.WRAP)
        text_label.set_width(lv.pct(100))
        text_label.set_style_text_opa(lv.OPA._80, lv.PART.MAIN)
        text_label.add_flag(lv.obj.FLAG.EVENT_BUBBLE)
        text_label.remove_flag(lv.obj.FLAG.SCROLLABLE)

    return card


def _refresh_drawer_notifications():
    global _drawer_notif_focusables
    if drawer_notifications_container is None or drawer_notifications_title is None:
        return

    # Remove stale notification buttons from the focus group before cleaning the container.
    if drawer_open:
        _remove_focusables_from_group(_drawer_notif_focusables)
    _drawer_notif_focusables = []

    notifications = NotificationManager.get_notifications()
    drawer_notifications_container.clean()

    if not notifications:
        drawer_notifications_title.set_text(lv.SYMBOL.BELL + " " + tr("Notifications"))
        empty_label = lv.label(drawer_notifications_container)
        empty_label.set_text(tr("No notifications"))
        empty_label.align(lv.ALIGN.TOP_LEFT, 0, 0)
        return

    drawer_notifications_title.set_text(
        lv.SYMBOL.BELL + " " + tr("Notifications") + " (" + str(len(notifications)) + ")"
    )

    for notification in notifications:
        btn = _build_drawer_notification_item(drawer_notifications_container, notification)
        _drawer_notif_focusables.append(btn)

    # If the drawer is already open, add the new buttons to the focus group immediately.
    if drawer_open:
        _add_focusables_to_group(_drawer_notif_focusables)


def _refresh_notification_widgets():
    notifications = NotificationManager.get_notifications()
    top_notification = notifications[0] if notifications else None
    _set_notification_icon(top_notification)
    _refresh_drawer_notifications()


def _register_notifications_listener():
    global _notifications_listener_registered
    if _notifications_listener_registered:
        return
    NotificationManager.register_listener(_refresh_notification_widgets, notify_immediately=False)
    _notifications_listener_registered = True

def toggle_drawer():
    if drawer_open:
        close_drawer()
    elif not InputManager.is_drawer_open_disabled():
        open_drawer()
    else:
        cb = InputManager._drawer_open_cb
        if cb:
            cb()

def open_drawer():
    global drawer_open, _pre_drawer_focused
    if InputManager.is_drawer_open_disabled():
        cb = InputManager._drawer_open_cb
        if cb:
            cb()
        return
    if _drawer_panel is None or drawer_open:
        return
    # Save the currently focused widget so we can restore it on close.
    group = lv.group_get_default()
    _pre_drawer_focused = group.get_focused() if group else None
    open_bar()
    _volume_slider.set_value(AudioManager.get_volume(), False)
    drawer_open = True
    _drawer_panel.show()
    _drawer_panel.widget.scroll_to(0, 0, False)  # make sure it's at the top
    _add_focusables_to_group(_drawer_focusables)
    _add_focusables_to_group(_drawer_notif_focusables)
    if _drawer_slider:
        lv.group_focus_obj(_drawer_slider)

def close_drawer(to_launcher=False, animate=True):
    global drawer_open, _pre_drawer_focused
    if _drawer_panel is None or not drawer_open:
        return
    from mpos.activity_navigator import get_foreground_app
    drawer_open = False
    fg = get_foreground_app()
    if __debug__: logger.debug("foreground app: %s", fg)
    if not to_launcher and fg is not None and "launcher" not in fg:
        if __debug__: logger.debug("close_drawer: also closing bar because to_launcher is %s and foreground_app_name is %s", to_launcher, fg)
        close_bar(animate=False)
    _drawer_panel.hide(animate=animate)
    _remove_focusables_from_group(_drawer_focusables)
    _remove_focusables_from_group(_drawer_notif_focusables)
    gc.collect()
    # Restore focus to wherever it was before the drawer was opened.
    if _pre_drawer_focused is not None:
        try:
            lv.group_focus_obj(_pre_drawer_focused)
        except Exception:
            pass
        _pre_drawer_focused = None

def open_bar():
    global bar_open
    if __debug__: logger.debug("opening bar...")
    if _bar_panel is None or bar_open:
        if __debug__: logger.debug("bar already open")
        return
    bar_open = True
    _bar_panel.show()
    _add_focusables_to_group(_bar_focusables)

def close_bar(animate=True):
    global bar_open
    if _bar_panel is None or not bar_open:
        return
    bar_open = False
    _bar_panel.hide(animate=animate)
    _remove_focusables_from_group(_bar_focusables)
    gc.collect()




def create_notification_bar():
    global notification_bar, notification_icon_label, _bar_panel, time_label
    # The bar is a singleton; recreating it would leak timers that reference
    # the old labels and eventually crash when they fire.
    if notification_bar is not None:
        return
    # Create notification bar
    _update_bar_height()
    notification_bar = lv.obj(lv.layer_top())
    notification_bar.set_size(lv.pct(100), AppearanceManager.NOTIFICATION_BAR_HEIGHT)
    hidden_y = -AppearanceManager.NOTIFICATION_BAR_HEIGHT
    notification_bar.set_pos(0, hidden_y)
    notification_bar.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)
    notification_bar.set_scroll_dir(lv.DIR.NONE)
    notification_bar.set_style_border_width(1, lv.PART.MAIN)
    notification_bar.set_style_border_side(lv.BORDER_SIDE.BOTTOM, lv.PART.MAIN)
    notification_bar.set_style_pad_ver(0, lv.PART.MAIN)
    notification_bar.set_flex_flow(lv.FLEX_FLOW.ROW)
    notification_bar.set_flex_align(lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.CENTER, lv.FLEX_ALIGN.CENTER)
    notification_bar.set_style_radius(0, lv.PART.MAIN)
    notification_bar.remove_flag(lv.obj.FLAG.CLICKABLE)
    # Create SlidePanel for the bar
    _bar_panel = SlidePanel(notification_bar, shown_y=0, hidden_y=hidden_y,
                            duration=BAR_ANIM_DURATION, use_hidden_flag=False)
    # Time label
    time_label = lv.label(notification_bar)
    time_label.set_text("00:00:00")

    notification_icon_label = lv.label(notification_bar)
    notification_icon_label.set_text(lv.SYMBOL.BELL)
    notification_icon_label.add_flag(lv.obj.FLAG.HIDDEN)

    temp_label = lv.label(notification_bar)
    temp_label.set_text("00°C")
    temp_label.set_flex_grow(1)
    # WiFi icon
    wifi_icon = lv.label(notification_bar)
    wifi_icon.set_text(lv.SYMBOL.WIFI)
    wifi_icon.add_flag(lv.obj.FLAG.HIDDEN)

    # Battery percentage
    if BatteryManager.has_battery():
        # Battery icon
        battery_icon = lv.label(notification_bar)
        battery_icon.set_text(lv.SYMBOL.BATTERY_FULL)
        #battery_icon.align_to(battery_label, lv.ALIGN.OUT_LEFT_MID, 0, 0)
        battery_icon.add_flag(lv.obj.FLAG.HIDDEN) # keep it hidden until it has a correct value
        def update_battery_icon(timer=None):
            try:
                percent = BatteryManager.get_battery_percentage()
            except Exception as e:
                logger.error("BatteryManager.get_battery_percentage got exception, not updating battery_icon: %s", e)
                return
            if percent > 80:
                battery_icon.set_text(lv.SYMBOL.BATTERY_FULL)
            elif percent > 60:
                battery_icon.set_text(lv.SYMBOL.BATTERY_3)
            elif percent > 40:
                battery_icon.set_text(lv.SYMBOL.BATTERY_2)
            elif percent > 20:
                battery_icon.set_text(lv.SYMBOL.BATTERY_1)
            else:
                battery_icon.set_text(lv.SYMBOL.BATTERY_EMPTY)
            battery_icon.remove_flag(lv.obj.FLAG.HIDDEN)
            # Percentage is not shown for now:
            #battery_label.set_text(f"{round(percent)}%")
            #battery_label.remove_flag(lv.obj.FLAG.HIDDEN)
        update_battery_icon() # run it immediately instead of waiting for the timer
        _screen_timers.append(lv.timer_create(update_battery_icon, BATTERY_ICON_UPDATE_INTERVAL, None))

    # Update time
    def update_time(timer):
        now = mpos.time.localtime()
        time_label.set_text(f"{now[3]:02d}:{now[4]:02d}:{now[5]:02d}")

    def update_wifi_icon(timer):
        from mpos import WifiService
        if WifiService.is_connected():
            wifi_icon.remove_flag(lv.obj.FLAG.HIDDEN)
        else:
            wifi_icon.add_flag(lv.obj.FLAG.HIDDEN)

    # Get temperature sensor via SensorManager
    from mpos import SensorManager
    temp_sensor = None
    if SensorManager.is_available():
        # Prefer MCU temperature (more stable) over IMU temperature
        temp_sensor = SensorManager.get_default_sensor(SensorManager.TYPE_SOC_TEMPERATURE)
        if not temp_sensor:
            temp_sensor = SensorManager.get_default_sensor(SensorManager.TYPE_IMU_TEMPERATURE)

    def update_temperature(timer):
        if temp_sensor:
            temp = SensorManager.read_sensor(temp_sensor)
            if temp is not None:
                temp_label.set_text(f"{round(temp)}°C")
            else:
                temp_label.set_text("--°C")
        else:
            temp_label.set_text("42°C")

    _screen_timers.append(lv.timer_create(update_time, CLOCK_UPDATE_INTERVAL, None))
    _screen_timers.append(lv.timer_create(update_temperature, TEMPERATURE_UPDATE_INTERVAL, None))
    #lv.timer_create(update_memfree, MEMFREE_UPDATE_INTERVAL, None)
    _screen_timers.append(lv.timer_create(update_wifi_icon, WIFI_ICON_UPDATE_INTERVAL, None))
    if PowerManager.get_state() == PowerManager.STATE_OFF:
        _set_screen_timers_paused(True)

    _register_notifications_listener()
    _refresh_notification_widgets()



def _add_drawer_slider(parent, title, minimum, value):
    row = lv.obj(parent)
    row.set_size(lv.pct(100), lv.SIZE_CONTENT)
    row.set_style_pad_all(0, lv.PART.MAIN)
    row.set_style_border_width(0, lv.PART.MAIN)
    row.set_style_bg_opa(lv.OPA.TRANSP, lv.PART.MAIN)
    row.remove_flag(lv.obj.FLAG.SCROLLABLE)
    row.add_flag(lv.obj.FLAG.EVENT_BUBBLE)
    row.set_flex_flow(lv.FLEX_FLOW.ROW)
    row.set_flex_align(lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.CENTER, lv.FLEX_ALIGN.CENTER)
    label = lv.label(row)
    label.set_text(title)
    slider = lv.slider(row)
    slider.set_range(minimum, 100)
    slider.set_value(value, False)
    slider.set_flex_grow(1)
    slider.add_flag(lv.obj.FLAG.EVENT_BUBBLE)
    _register_focus_callbacks(slider)
    _drawer_focusables.append(slider)
    return slider


def create_drawer():
    global drawer, drawer_notifications_title, drawer_notifications_container, _drawer_panel
    global _drawer_slider, _volume_slider
    # The drawer is a singleton; recreating it would leak duplicate widgets,
    # focusables and event callbacks onto layer_top.
    if drawer is not None:
        return
    drawer = lv.obj(lv.layer_top())
    # Fill from below the notification bar down to the bottom edge of the
    # screen so no strip of the underlying app stays visible (and tappable)
    # beneath the open drawer.
    if DisplayMetrics.height():
        drawer_height = DisplayMetrics.height() - AppearanceManager.NOTIFICATION_BAR_HEIGHT
    else:
        drawer_height = DisplayMetrics.pct_of_height(90)
    shown_y = AppearanceManager.NOTIFICATION_BAR_HEIGHT
    hidden_y = shown_y - drawer_height  # slides up off-screen
    drawer.set_size(lv.pct(100), drawer_height)
    drawer.set_pos(0, hidden_y)  # start hidden
    drawer.set_scroll_dir(lv.DIR.VER)
    drawer.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)
    drawer.add_flag(lv.obj.FLAG.CLICKABLE)
    drawer.set_style_border_width(0, lv.PART.MAIN)
    drawer.set_style_radius(0, lv.PART.MAIN)
    drawer.add_flag(lv.obj.FLAG.HIDDEN)
    drawer.add_event_cb(drawer_scroll_callback, lv.EVENT.PRESSED, None)
    drawer.add_event_cb(drawer_scroll_callback, lv.EVENT.PRESSING, None)
    drawer.add_event_cb(drawer_scroll_callback, lv.EVENT.RELEASED, None)
    drawer.add_event_cb(drawer_scroll_callback, lv.EVENT.SCROLL_BEGIN, None)
    drawer.add_event_cb(drawer_scroll_callback, lv.EVENT.SCROLL, None)
    drawer.add_event_cb(drawer_scroll_callback, lv.EVENT.SCROLL_END, None)
    # Create SlidePanel for the drawer
    _drawer_panel = SlidePanel(drawer, shown_y=shown_y, hidden_y=hidden_y,
                               duration=DRAWER_ANIM_DURATION, use_hidden_flag=True)

    # ── Outer flex-column: stacks top_group + notifications section ──────────
    outer = lv.obj(drawer)
    outer.set_width(lv.pct(100))
    outer.set_height(lv.SIZE_CONTENT)
    outer.align(lv.ALIGN.TOP_LEFT, 0, 0)
    outer.set_style_pad_all(0, lv.PART.MAIN)
    outer.set_style_pad_row(min(8, DisplayMetrics.height() // 40), lv.PART.MAIN)
    outer.set_style_border_width(0, lv.PART.MAIN)
    outer.set_style_radius(0, lv.PART.MAIN)
    outer.set_style_bg_opa(lv.OPA.TRANSP, lv.PART.MAIN)
    outer.remove_flag(lv.obj.FLAG.SCROLLABLE)
    outer.set_layout(lv.LAYOUT.FLEX)
    outer.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    outer.set_flex_align(lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.START)

    # ── Top section: FLOW COLUMN container (sliders + icon row) ──────────
    top_group = lv.obj(outer)
    top_group.set_width(lv.pct(100))
    top_group.set_height(lv.SIZE_CONTENT)
    top_group.align(lv.ALIGN.TOP_MID, 0, 0)
    top_group.set_style_pad_all(0, lv.PART.MAIN)
    top_group.set_style_pad_row(2, lv.PART.MAIN)
    top_group.set_style_border_width(0, lv.PART.MAIN)
    top_group.set_style_radius(0, lv.PART.MAIN)
    top_group.set_style_bg_opa(lv.OPA.TRANSP, lv.PART.MAIN)
    top_group.remove_flag(lv.obj.FLAG.SCROLLABLE)
    top_group.set_layout(lv.LAYOUT.FLEX)
    top_group.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    top_group.set_flex_align(lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.CENTER, lv.FLEX_ALIGN.CENTER)

    # ── Brightness row ───────────────────────────────────────────────────────
    brightness_int = DisplayManager.get_brightness()

    _drawer_slider = _add_drawer_slider(top_group, "Brightness", 1, brightness_int)

    def brightness_slider_changed(e):
        brightness_int = _drawer_slider.get_value()
        DisplayManager.set_brightness(brightness_int, persist=False)
    def brightness_slider_released(e):
        brightness_int = _drawer_slider.get_value()
        DisplayManager.set_brightness(brightness_int)
    _drawer_slider.add_event_cb(brightness_slider_changed, lv.EVENT.VALUE_CHANGED, None)
    _drawer_slider.add_event_cb(brightness_slider_released, lv.EVENT.RELEASED, None)

    _volume_slider = _add_drawer_slider(top_group, "Volume", 0, AudioManager.get_volume())
    _volume_slider.add_event_cb(lambda e: AudioManager.set_volume(_volume_slider.get_value()), lv.EVENT.VALUE_CHANGED, None)
    _volume_slider.add_event_cb(lambda e: AudioManager.save_volume(), lv.EVENT.RELEASED, None)

    # ── Icon-only button row ─────────────────────────────────────────────────
    icon_row = lv.obj(top_group)
    icon_row.set_width(lv.pct(100))
    icon_row.set_height(lv.SIZE_CONTENT)
    #icon_row.set_style_pad_all(0, lv.PART.MAIN)
    icon_row.set_style_pad_all(5, lv.PART.MAIN)
    icon_row.set_style_pad_column(5, lv.PART.MAIN)
    icon_row.set_style_border_width(0, lv.PART.MAIN)
    icon_row.set_style_radius(0, lv.PART.MAIN)
    icon_row.set_style_bg_opa(lv.OPA.TRANSP, lv.PART.MAIN)
    icon_row.remove_flag(lv.obj.FLAG.SCROLLABLE)
    icon_row.set_layout(lv.LAYOUT.FLEX)
    icon_row.set_flex_flow(lv.FLEX_FLOW.ROW)
    icon_row.set_flex_align(lv.FLEX_ALIGN.SPACE_EVENLY, lv.FLEX_ALIGN.CENTER, lv.FLEX_ALIGN.CENTER)

    # WiFi button
    wifi_btn = lv.button(icon_row)
    wifi_btn.set_style_pad_all(4, lv.PART.MAIN)
    wifi_label = lv.label(wifi_btn)
    wifi_label.set_text(lv.SYMBOL.WIFI)
    wifi_label.center()
    def wifi_event(e):
        close_drawer()
        AppManager.start_app("com.micropythonos.settings.wifi")
    wifi_btn.add_event_cb(wifi_event, lv.EVENT.CLICKED, None)
    wifi_btn.add_flag(lv.obj.FLAG.EVENT_BUBBLE)
    _register_focus_callbacks(wifi_btn)
    _drawer_focusables.append(wifi_btn)

    # Settings button
    settings_btn = lv.button(icon_row)
    settings_btn.set_style_pad_all(4, lv.PART.MAIN)
    settings_label = lv.label(settings_btn)
    settings_label.set_text(lv.SYMBOL.SETTINGS)
    settings_label.center()
    def settings_event(e):
        close_drawer()
        AppManager.start_app("com.micropythonos.settings")
    settings_btn.add_event_cb(settings_event, lv.EVENT.CLICKED, None)
    settings_btn.add_flag(lv.obj.FLAG.EVENT_BUBBLE)
    _register_focus_callbacks(settings_btn)
    _drawer_focusables.append(settings_btn)

    # Launcher (Home) button
    launcher_btn = lv.button(icon_row)
    launcher_btn.set_style_pad_all(4, lv.PART.MAIN)
    launcher_label = lv.label(launcher_btn)
    launcher_label.set_text(lv.SYMBOL.HOME)
    launcher_label.center()
    def launcher_event(e):
        if __debug__: logger.debug("Launch button pressed!")
        def _on_drawer_hidden():
            _drawer_panel.on_hidden = None
            AppManager.refresh_apps()
            AppManager.restart_launcher()
        _drawer_panel.on_hidden = _on_drawer_hidden
        close_drawer(True)
    launcher_btn.add_event_cb(launcher_event, lv.EVENT.CLICKED, None)
    launcher_btn.add_flag(lv.obj.FLAG.EVENT_BUBBLE)
    _register_focus_callbacks(launcher_btn)
    _drawer_focusables.append(launcher_btn)

    # Reset button
    restart_btn = lv.button(icon_row)
    restart_btn.set_style_pad_all(4, lv.PART.MAIN)
    restart_label = lv.label(restart_btn)
    restart_label.set_text(lv.SYMBOL.REFRESH)
    restart_label.center()
    def reset_cb(e):
        from .view import remove_and_stop_current_activity
        remove_and_stop_current_activity()
        import machine
        if hasattr(machine, 'reset'):
            machine.reset()
        elif hasattr(machine, 'soft_reset'):
            machine.soft_reset()
        else:
            logger.warning("machine has no reset or soft_reset method available")
    restart_btn.add_event_cb(reset_cb, lv.EVENT.CLICKED, None)
    restart_btn.add_flag(lv.obj.FLAG.EVENT_BUBBLE)
    _register_focus_callbacks(restart_btn)
    _drawer_focusables.append(restart_btn)

    # Power-off button
    poweroff_btn = lv.button(icon_row)
    poweroff_btn.set_style_pad_all(4, lv.PART.MAIN)
    poweroff_label = lv.label(poweroff_btn)
    poweroff_label.set_text(lv.SYMBOL.POWER)
    poweroff_label.center()
    def poweroff_cb(e):
        PowerManager.power_off()
    poweroff_btn.add_event_cb(poweroff_cb, lv.EVENT.CLICKED, None)
    poweroff_btn.add_flag(lv.obj.FLAG.EVENT_BUBBLE)
    _register_focus_callbacks(poweroff_btn)
    _drawer_focusables.append(poweroff_btn)

    # ── Notifications section ────────────────────────────────────────────────
    notif_section = lv.obj(outer)
    notif_section.set_width(lv.pct(100))
    notif_section.set_height(lv.SIZE_CONTENT)
    notif_section.set_style_pad_all(0, lv.PART.MAIN)
    notif_section.set_style_pad_row(4, lv.PART.MAIN)
    notif_section.set_style_border_width(0, lv.PART.MAIN)
    notif_section.set_style_radius(0, lv.PART.MAIN)
    notif_section.set_style_bg_opa(lv.OPA.TRANSP, lv.PART.MAIN)
    notif_section.remove_flag(lv.obj.FLAG.SCROLLABLE)
    notif_section.set_layout(lv.LAYOUT.FLEX)
    notif_section.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    notif_section.set_flex_align(lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.START)

    drawer_notifications_title = lv.label(notif_section)
    drawer_notifications_title.set_text(lv.SYMBOL.BELL + " " + tr("Notifications"))
    drawer_notifications_title.set_width(lv.pct(100))

    drawer_notifications_container = lv.obj(notif_section)
    drawer_notifications_container.set_width(lv.pct(100))
    drawer_notifications_container.set_height(lv.SIZE_CONTENT)
    drawer_notifications_container.set_style_pad_all(0, lv.PART.MAIN)
    drawer_notifications_container.set_style_pad_row(4, lv.PART.MAIN)
    drawer_notifications_container.set_style_border_width(0, lv.PART.MAIN)
    drawer_notifications_container.set_style_radius(0, lv.PART.MAIN)
    drawer_notifications_container.set_style_bg_opa(lv.OPA.TRANSP, lv.PART.MAIN)
    drawer_notifications_container.remove_flag(lv.obj.FLAG.SCROLLABLE)
    drawer_notifications_container.set_layout(lv.LAYOUT.FLEX)
    drawer_notifications_container.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    drawer_notifications_container.set_flex_align(lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.START, lv.FLEX_ALIGN.START)

    # Populate notifications now that the container exists
    refresh_layout()

    # Invisible spacer at the bottom of the outer flex column — makes the drawer
    # content taller than the viewport so LVGL scroll events fire, which is what
    # drawer_scroll_callback uses to detect the swipe-up-to-close gesture.
    spacer = lv.label(outer)
    spacer.set_text("")
    spacer.set_height(DisplayMetrics.pct_of_height(40))
    # Let press/drag gestures on any drawer content bubble up to the drawer
    # itself so drawer_scroll_callback sees swipe-up-to-close everywhere.
    for _bub in (outer, top_group, icon_row, notif_section,
                 drawer_notifications_container, spacer):
        try:
            _bub.add_flag(lv.obj.FLAG.EVENT_BUBBLE)
        except Exception:
            pass


def _update_bar_height():
    AppearanceManager.NOTIFICATION_BAR_HEIGHT = max(24, min(48, DisplayMetrics.min_dimension() // 12))


def refresh_layout():
    font = AppearanceManager.system_font()
    side = DisplayMetrics.min_dimension()
    inset = max(5, side // 24)
    notification_bar.set_style_text_font(font, lv.PART.MAIN)
    bounds = lv.point_t()
    lv.text_get_size(bounds, "00:00:00", font, 0, 0, 32767, lv.TEXT_FLAG.NONE)
    time_label.set_style_min_width(bounds.x, lv.PART.MAIN)
    notification_bar.set_style_pad_hor(inset, lv.PART.MAIN)
    notification_bar.set_style_pad_column(inset, lv.PART.MAIN)
    drawer.set_style_text_font(font, lv.PART.MAIN)
    drawer.set_style_pad_hor(inset, lv.PART.MAIN)
    drawer.set_style_pad_ver(inset // 2, lv.PART.MAIN)
    drawer_notifications_title.set_style_text_font(AppearanceManager.system_font(heading=True), lv.PART.MAIN)
    slider_gap = AppearanceManager.NOTIFICATION_BAR_HEIGHT // 2
    label_width = min(AppearanceManager.system_font_size() * 6, DisplayMetrics.pct_of_width(42))
    for slider in (_drawer_slider, _volume_slider):
        row = slider.get_parent()
        row.get_child(0).set_width(label_width)
        row.set_style_pad_column(slider_gap, lv.PART.MAIN)
        row.set_style_pad_right(slider_gap, lv.PART.MAIN)
        row.set_style_pad_ver(max(3, side // 40), lv.PART.MAIN)
        slider.set_ext_click_area(max(5, side // 50))
        slider.set_height(max(12, side // 32))
    buttons = _drawer_focusables[2:]
    available = DisplayMetrics.width() - 2 * inset - 5 * (len(buttons) + 1)
    button_size = min(side // 5, available // len(buttons))
    symbol_font = FontManager.getFont(min(28, button_size // 2))
    # Built-in symbol fonts stop at 28 px. Enlarge only the centred glyphs.
    symbol_scale = 320 if side >= 600 else 256
    for button in buttons:
        button.set_size(button_size, button_size)
        button.set_style_text_font(symbol_font, lv.PART.MAIN)
        symbol = button.get_child(0)
        symbol.set_style_transform_pivot_x(lv.pct(50), lv.PART.MAIN)
        symbol.set_style_transform_pivot_y(lv.pct(50), lv.PART.MAIN)
        symbol.set_style_transform_scale(symbol_scale, lv.PART.MAIN)
    _refresh_notification_widgets()


def move_to_display():
    global _pre_drawer_focused
    if notification_bar is None or drawer is None:
        return
    close_drawer(animate=False)
    close_bar(animate=False)
    _pre_drawer_focused = None
    new_layer = lv.layer_top()
    notification_bar.set_parent(new_layer)
    drawer.set_parent(new_layer)
    _update_bar_height()
    refresh_layout()
    bar_h = AppearanceManager.NOTIFICATION_BAR_HEIGHT
    notification_bar.set_size(lv.pct(100), bar_h)
    notification_bar.set_pos(0, -bar_h)
    _bar_panel.shown_y = 0
    _bar_panel.hidden_y = -bar_h
    drawer_h = DisplayMetrics.height() - bar_h if DisplayMetrics.height() else DisplayMetrics.pct_of_height(90)
    drawer.set_size(lv.pct(100), drawer_h)
    _drawer_panel.shown_y = bar_h
    _drawer_panel.hidden_y = bar_h - drawer_h
    drawer.set_pos(0, bar_h - drawer_h)
    logger.warning("topmenu moved, drawer_h=%d" % (drawer_h))


def drawer_scroll_callback(event):
    global scroll_start_y, _press_start_y, _press_start_x
    event_code = event.get_code()
    try:
        from .event import get_event_name as _ev_name
        _ev_label = _ev_name(event_code)
    except Exception:
        _ev_label = str(event_code)
    x, y = InputManager.pointer_xy()
    try:
        _t = event.get_target_obj()
        _t_label = _t.__class__.__name__ if _t is not None else "None"
    except Exception as _e:
        _t_label = "<?>:%s" % (_e,)
    if __debug__: logger.debug("drawer cb %s x=%s y=%s open=%s press=(%s,%s) scroll=%s target=%s",
                               _ev_label, x, y, drawer_open,
                               _press_start_x, _press_start_y, scroll_start_y, _t_label)
    _threshold = AppearanceManager.NOTIFICATION_BAR_HEIGHT
    if event_code == lv.EVENT.PRESSED:
        if y >= 0:
            _press_start_x = x
            _press_start_y = y
        else:
            _press_start_x = None
            _press_start_y = None
    elif event_code == lv.EVENT.PRESSING:
        if _press_start_y is not None and y >= 0:
            _diff = y - _press_start_y
            if __debug__: logger.debug("drawer pressing diff=%s threshold=-%s", _diff, _threshold)
            if _diff < -_threshold:
                if __debug__: logger.debug("drawer pressing swipe-up detected, closing")
                _press_start_x = None
                _press_start_y = None
                scroll_start_y = None
                close_drawer()
    elif event_code == lv.EVENT.RELEASED:
        if _press_start_y is not None and y >= 0:
            _diff = y - _press_start_y
            if __debug__: logger.debug("drawer released diff=%s threshold=-%s", _diff, _threshold)
            if _diff < -_threshold:
                if __debug__: logger.debug("drawer released swipe-up detected, closing")
                _press_start_x = None
                _press_start_y = None
                scroll_start_y = None
                close_drawer()
                return
        _press_start_x = None
        _press_start_y = None
    elif event_code == lv.EVENT.SCROLL_BEGIN and scroll_start_y is None:
        scroll_start_y = y
    elif event_code == lv.EVENT.SCROLL and scroll_start_y is not None:
        diff = y - scroll_start_y
        if __debug__: logger.debug("drawer scroll diff=%s threshold=-%s", diff, _threshold)
        if diff < -_threshold:
            if __debug__: logger.debug("drawer scroll swipe-up detected, closing")
            scroll_start_y = None
            _press_start_x = None
            _press_start_y = None
            close_drawer()
    elif event_code == lv.EVENT.SCROLL_END:
        scroll_start_y = None
    elif event_code == lv.EVENT.PRESS_LOST or event_code == lv.EVENT.CANCEL:
        _press_start_x = None
        _press_start_y = None
