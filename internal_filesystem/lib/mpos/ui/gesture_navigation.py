import logging
import lvgl as lv
from lvgl import LvReferenceError
from .widget_animator import WidgetAnimator
from .view import back_screen
from mpos.ui import topmenu as topmenu
from .display_metrics import DisplayMetrics
from .appearance_manager import AppearanceManager

logger = logging.getLogger(__name__)

BACK_SWIPE_KEY = "back_swipe_percent"
BACK_SWIPE_PERCENTAGES = ("5", "10", "15", "20", "25")
DEFAULT_BACK_SWIPE_PERCENT = "10"
back_swipe_percent = int(DEFAULT_BACK_SWIPE_PERCENT)

downbutton = None
backbutton = None
back_rect = None
top_rect = None
down_start_x = 0
down_start_y = 0
back_start_y = 0
back_start_x = 0
short_movement_threshold = 10
backbutton_visible = False
downbutton_visible = False
system_gestures_enabled = True

def is_short_movement(dx, dy):
    return dx < short_movement_threshold and dy < short_movement_threshold

def _delete_gesture_objects(rect, button):
    for obj in (rect, button):
        if obj is not None:
            try:
                obj.delete()
            except Exception:
                pass

def _apply_gesture_state(rect):
    if rect is None:
        return
    if system_gestures_enabled:
        rect.remove_flag(lv.obj.FLAG.HIDDEN)
        rect.add_flag(lv.obj.FLAG.CLICKABLE)
    else:
        rect.add_flag(lv.obj.FLAG.HIDDEN)
        # A hidden but clickable zone still wins the hit test, which is exactly
        # what takes the touch away from the foreground activity.
        rect.remove_flag(lv.obj.FLAG.CLICKABLE)

def set_system_gestures_enabled(enabled):
    """Turn the top/left edge swipes off for immersive input, or back on.

    The foreground activity declares this through
    ``Activity.system_gestures_enabled``; the view applies it whenever the
    foreground changes.
    """
    global system_gestures_enabled, backbutton_visible, downbutton_visible
    system_gestures_enabled = bool(enabled)
    _apply_gesture_state(back_rect)
    _apply_gesture_state(top_rect)
    if not system_gestures_enabled:
        backbutton_visible = False
        downbutton_visible = False
        for button in (backbutton, downbutton):
            if button is not None:
                button.add_flag(lv.obj.FLAG.HIDDEN)


def _passthrough_click(x, y, indev):
    obj = lv.indev_search_obj(lv.screen_active(), lv.point_t({'x': x, 'y': y}))
    if obj:
        try:
            obj.send_event(lv.EVENT.PRESSED, indev)
            obj.send_event(lv.EVENT.CLICKED, indev)
            obj.send_event(lv.EVENT.RELEASED, indev) # gets lost
        except LvReferenceError as e:
            logger.error("Object to click is gone: %s", e)

def set_back_swipe_percent(value):
    global back_swipe_percent
    back_swipe_percent = int(value if value in BACK_SWIPE_PERCENTAGES else DEFAULT_BACK_SWIPE_PERCENT)

def _back_swipe_cb(event):
    global backbutton, back_start_y, back_start_x, backbutton_visible
    event_code = event.get_code()
    indev = lv.indev_active()
    if not indev:
        return
    point = lv.point_t()
    indev.get_point(point)
    x = point.x
    y = point.y
    if event_code == lv.EVENT.PRESSED:
        back_start_y = y
        back_start_x = x
        return
    dx = x - back_start_x
    dy = abs(y - back_start_y)
    ready = dx >= short_movement_threshold and dx > dy and dx * 100 >= DisplayMetrics.width() * back_swipe_percent
    should_show = event_code == lv.EVENT.PRESSING and ready
    if should_show != backbutton_visible:
        backbutton_visible = should_show
        if should_show:
            backbutton.remove_flag(lv.obj.FLAG.HIDDEN)
        else:
            backbutton.add_flag(lv.obj.FLAG.HIDDEN)
    if should_show:
        backbutton.set_pos(x // 10, back_start_y)
    if event_code == lv.EVENT.RELEASED:
        if ready:
            back_screen()
        elif is_short_movement(abs(dx), dy):
            _passthrough_click(x, y, indev)

def _top_swipe_cb(event):
    if topmenu.drawer_open:
        if __debug__: logger.debug("ignoring top swipe gesture because drawer is open")
        return

    global downbutton, down_start_x, down_start_y, downbutton_visible
    event_code = event.get_code()
    indev = lv.indev_active()
    if not indev:
        return
    point = lv.point_t()
    indev.get_point(point)
    x = point.x
    y = point.y
    dx = abs(x - down_start_x)
    dy = abs(y - down_start_y)
    dy_signed = y - down_start_y
    if event_code == lv.EVENT.PRESSED:
        down_start_x = x
        down_start_y = y
    elif event_code == lv.EVENT.PRESSING:
        should_show = not is_short_movement(dx, dy)
        if should_show != downbutton_visible:
            downbutton_visible = should_show
            WidgetAnimator.smooth_show(downbutton) if should_show else WidgetAnimator.smooth_hide(downbutton)
        downbutton.set_pos(down_start_x, round(y / 10))
    elif event_code == lv.EVENT.PRESS_LOST:
        if downbutton_visible:
            downbutton_visible = False
            WidgetAnimator.smooth_hide(downbutton)
    elif event_code == lv.EVENT.RELEASED:
        if downbutton_visible:
            downbutton_visible = False
            WidgetAnimator.smooth_hide(downbutton)
        dx = abs(x - down_start_x)
        dy = abs(y - down_start_y)
        dy_signed = y - down_start_y
        if dy_signed <= -(AppearanceManager.NOTIFICATION_BAR_HEIGHT // 2):
            topmenu.close_bar()
        elif y > DisplayMetrics.height() / 5:
            topmenu.open_drawer()
        elif is_short_movement(dx, dy):
            _passthrough_click(x, y, indev)

def handle_back_swipe():
    global backbutton, back_rect, backbutton_visible
    from ..shared_preferences import SharedPreferences
    prefs = SharedPreferences("com.micropythonos.settings")
    set_back_swipe_percent(prefs.get_string(BACK_SWIPE_KEY, DEFAULT_BACK_SWIPE_PERCENT))
    backbutton_visible = False
    _delete_gesture_objects(back_rect, backbutton)
    rect = lv.obj(lv.layer_top())
    back_rect = rect
    rect.set_size(AppearanceManager.NOTIFICATION_BAR_HEIGHT, lv.layer_top().get_height()-AppearanceManager.NOTIFICATION_BAR_HEIGHT) # narrow because it overlaps buttons
    rect.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)
    rect.set_scroll_dir(lv.DIR.NONE)
    rect.add_flag(lv.obj.FLAG.CLICKABLE)
    rect.set_pos(0, AppearanceManager.NOTIFICATION_BAR_HEIGHT)
    style = lv.style_t()
    style.init()
    style.set_bg_opa(lv.OPA.TRANSP)
    style.set_border_width(0)
    style.set_radius(0)
    rect.add_style(style, 0)
    rect.add_event_cb(_back_swipe_cb, lv.EVENT.PRESSED, None)
    rect.add_event_cb(_back_swipe_cb, lv.EVENT.PRESSING, None)
    rect.add_event_cb(_back_swipe_cb, lv.EVENT.RELEASED, None)
    rect.add_event_cb(_back_swipe_cb, lv.EVENT.PRESS_LOST, None)
    # button with label that shows up during the dragging:
    backbutton = lv.button(lv.layer_top())
    backbutton.set_pos(0, round(lv.layer_top().get_height() / 2))
    backbutton.add_flag(lv.obj.FLAG.HIDDEN)
    backbutton.add_state(lv.STATE.DISABLED)
    backlabel = lv.label(backbutton)
    # lv.SYMBOL.NEW_LINE (FontAwesome U+F149, "↵") instead of
    # lv.SYMBOL.LEFT (chevron-left "‹"). Same FontAwesome font range,
    # which MPOS already relies on via `keyboard.py`'s Enter key, so
    # availability is guaranteed — but the return-arrow shape maps to
    # the universal "back" / "go back" / "return" affordance from
    # physical-keyboard convention more directly than the chevron does.
    # Renders as a hooked left-pointing arrow at the existing 18 pt
    # weight that matches the surrounding chrome.
    backlabel.set_text(lv.SYMBOL.NEW_LINE)
    backlabel.set_style_text_font(lv.font_montserrat_18, lv.PART.MAIN)
    backlabel.center()
    _apply_gesture_state(rect)

def handle_top_swipe():
    global downbutton, top_rect
    _delete_gesture_objects(top_rect, downbutton)
    rect = lv.obj(lv.layer_top())
    top_rect = rect
    rect.set_size(lv.pct(100), AppearanceManager.NOTIFICATION_BAR_HEIGHT)
    rect.set_pos(0, 0)
    rect.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)
    rect.add_flag(lv.obj.FLAG.CLICKABLE)
    style = lv.style_t()
    style.init()
    style.set_bg_opa(lv.OPA.TRANSP)
    style.set_border_width(0)
    style.set_radius(0)
    rect.add_style(style, 0)
    rect.add_event_cb(_top_swipe_cb, lv.EVENT.PRESSED, None)
    rect.add_event_cb(_top_swipe_cb, lv.EVENT.PRESSING, None)
    rect.add_event_cb(_top_swipe_cb, lv.EVENT.RELEASED, None)
    rect.add_event_cb(_top_swipe_cb, lv.EVENT.PRESS_LOST, None)
    # button with label that shows up during the dragging:
    downbutton = lv.button(lv.layer_top())
    downbutton.set_pos(0, round(lv.layer_top().get_height() / 2))
    downbutton.add_flag(lv.obj.FLAG.HIDDEN)
    downbutton.add_state(lv.STATE.DISABLED)
    downlabel = lv.label(downbutton)
    downlabel.set_text(lv.SYMBOL.DOWN)
    downlabel.set_style_text_font(lv.font_montserrat_18, lv.PART.MAIN)
    downlabel.center()
    _apply_gesture_state(rect)
