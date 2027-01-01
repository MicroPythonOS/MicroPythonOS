import logging
import lvgl as lv
import sys

from .font_manager import FontManager
from .input_manager import InputManager
from .topmenu import open_bar, close_drawer

logger = logging.getLogger(__name__)

screen_stack = []

# Screen that outlived its activity because it was still on the display when
# the activity was removed. It cannot be deleted right away, so the next
# screen load frees it through LVGL's auto_del.
_orphan_screen = None

_DEFAULT_TRANSITION_MS = 0
_SLIDE_PICTURE_HEADROOM = 64 * 1024
_slide_pictures = []


def _set_activity_wake_lock(activity, enabled):
    if activity is None or not getattr(activity, "keep_screen_on", False):
        return
    from ..power_manager import PowerManager
    if enabled:
        PowerManager.acquire_wake_lock("activity")
    else:
        PowerManager.release_wake_lock("activity")


def _snapshot_for_slide(screen):
    width = screen.get_width()
    height = screen.get_height()
    size = width * height * 2
    buf = bytearray(size)
    try:
        headroom = bytearray(_SLIDE_PICTURE_HEADROOM)
    except MemoryError:
        return None
    del headroom
    dsc = lv.image_dsc_t()
    lv.snapshot_take_to_buf(screen, lv.COLOR_FORMAT.RGB565, dsc, buf, size)
    if int(dsc.header.w) <= 0 or int(dsc.header.h) <= 0:
        return None
    return dsc, buf


def _release_slide_picture(picture):
    for i, kept in enumerate(_slide_pictures):
        if kept is picture:
            del _slide_pictures[i]
            return


def _show_slide_picture(screen, picture):
    dsc, _ = picture
    screen.set_style_pad_all(0, lv.PART.MAIN)
    screen.set_style_border_width(0, lv.PART.MAIN)
    screen.remove_flag(lv.obj.FLAG.SCROLLABLE)
    image = lv.image(screen)
    image.add_flag(lv.obj.FLAG.FLOATING)
    image.set_pos(0, 0)
    image.set_src(dsc)
    _slide_pictures.append(picture)
    image.add_event_cb(lambda e, kept=picture: _release_slide_picture(kept), lv.EVENT.DELETE, None)


def close_top_layer_msgboxes():
    top = lv.layer_top()
    if not top:
        return
    i = 0
    while i < top.get_child_count_by_type(lv.msgbox_backdrop_class):
        child = top.get_child_by_type(i, lv.msgbox_backdrop_class)
        msgbox = child.get_child_by_type(0, lv.msgbox_class)
        if msgbox:
            msgbox.close()
        i += 1

def _apply_system_gestures():
    from . import gesture_navigation
    activity = screen_stack[-1][0] if screen_stack else None
    gesture_navigation.set_system_gestures_enabled(
        True if activity is None
        else getattr(activity, "system_gestures_enabled", True))

def _drop_keys_pressed_on_the_previous_screen():
    """Swallow the release of a key that was pressed before a screen change.

    LVGL sends a key's CLICKED to whatever object is focused when the
    *release* arrives. If the activity changed in between - a game quitting
    from its own menu, a dialog answered with ENTER - that object belongs to
    the new screen, and it acts on a click nobody made: the launcher starts the
    app that happens to be focused. The press is already gone with its own
    screen, so swallow the rest of it (`lv_indev_wait_release`) instead of
    handing the new screen a click.

    Only a keypad that is *pressed* right now gets the flag: one that is
    released has nothing left to swallow, and setting it there would eat the
    next real press.
    """
    for indev in InputManager.list_indevs():
        try:
            if indev.get_type() != lv.INDEV_TYPE.KEYPAD:
                continue
            if indev.get_state() == lv.INDEV_STATE.PRESSED:
                indev.wait_release()
        except (AttributeError, TypeError):
            # A driver that does not expose the state (or is not an LVGL indev)
            # has nothing to swallow; it also cannot straddle a screen change.
            continue


def setContentView(new_activity, new_screen):
    global screen_stack, _orphan_screen
    if screen_stack:
        current_activity, current_screen, current_focusgroup, _ = screen_stack[-1]
        _set_activity_wake_lock(current_activity, False)
        try:
            current_activity.onPause(current_screen)
        except Exception as e:
            logger.error("onPause caught exception:")
            sys.print_exception(e)
        try:
            current_activity.onStop(current_screen)
        except Exception as e:
            logger.error("onStop caught exception:")
            sys.print_exception(e)

    close_top_layer_msgboxes()

    screen_stack.append((new_activity, new_screen, lv.group_create(), None))

    if new_activity:
        try:
            new_activity.onStart(new_screen)
        except Exception as e:
            logger.error("onStart caught exception:")
            sys.print_exception(e)
            from mpos.ui.errordialog import show_app_error_dialog
            show_app_error_dialog(
                new_activity.appFullName, e, is_lifecycle=True
            )
    # An orphaned screen has no activity left to own it, so let the load
    # animation delete it once it is off the display.
    auto_del = _orphan_screen is not None and _orphan_screen == lv.screen_active()
    _orphan_screen = None
    # Most activities slide in. One that paints its own start-up sets this to
    # 0: a zero-duration load activates the screen at once, so a progress
    # repaint during a blocking start lands on it instead of the old screen.
    transition_ms = getattr(new_activity, "screen_transition_ms", _DEFAULT_TRANSITION_MS)
    if transition_ms:
        lv.screen_load_anim(
            new_screen, lv.SCREEN_LOAD_ANIM.OVER_LEFT, transition_ms, 0, auto_del)
    else:
        lv.screen_load_anim(
            new_screen, lv.SCREEN_LOAD_ANIM.NONE, 0, 0, auto_del)
    _drop_keys_pressed_on_the_previous_screen()
    _set_activity_wake_lock(new_activity, True)
    if new_activity:
        try:
            new_activity.onResume(new_screen)
        except Exception as e:
            logger.error("onResume caught exception:")
            sys.print_exception(e)
            _set_activity_wake_lock(new_activity, False)
            from mpos.ui.errordialog import show_app_error_dialog
            show_app_error_dialog(
                new_activity.appFullName, e, is_lifecycle=True
            )
    _apply_system_gestures()

def remove_and_stop_all_activities():
    global screen_stack
    while len(screen_stack):
        remove_and_stop_current_activity()
    # Every app is gone. Drop the cached TTF fonts.
    FontManager._clear_cache()
    lv.image.cache_drop(None)

def remove_and_stop_current_activity():
    global _orphan_screen
    current_activity, current_screen, current_focusgroup, _ = screen_stack.pop()
    if current_activity:
        _set_activity_wake_lock(current_activity, False)
        try:
            current_activity.onPause(current_screen)
        except Exception as e:
            logger.error("onPause caught exception:")
            sys.print_exception(e)
        try:
            current_activity.onStop(current_screen)
        except Exception as e:
            logger.error("onStop caught exception:")
            sys.print_exception(e)
        try:
            current_activity.onDestroy(current_screen)
        except Exception as e:
            logger.error("onDestroy caught exception:")
            sys.print_exception(e)
        if current_screen:
            current_screen.clean()

    # Detach every widget of the current activity from the shared default
    # focus group. These widgets are still alive (screen is not deleted yet),
    # so remove_all_objs() safely clears the group without dereferencing
    # dangling pointers. Without this, the shared default group accumulates
    # references across activities and its entries turn into use-after-free
    # segfaults when a downstream LVGL operation iterates them.
    default_group = lv.group_get_default()
    if default_group:
        default_group.remove_all_objs()

    # LVGL holds every group in a global list, so the focus group that
    # setContentView() created for this activity needs an explicit delete().
    if current_focusgroup:
        current_focusgroup.delete()

    # clean() empties a screen but keeps the screen object itself. Delete it,
    # unless LVGL still points at it (shown, animating, or queued to load) —
    # deleting those would leave a dangling pointer, so hand such a screen to
    # the auto_del of the next screen load instead.
    if current_screen:
        display = lv.display_get_default()
        if display and current_screen in (
            display.get_screen_active(),
            display.get_screen_prev(),
            display.get_screen_loading(),
        ):
            _orphan_screen = current_screen
        else:
            current_screen.delete()

    _apply_system_gestures()

def finish_current_activity():
    """Remove the current activity and resume the one below it.

    This is the direct "finish" path; it does not ask onBackPressed().
    """
    global screen_stack, _orphan_screen

    if len(screen_stack) <= 1:
        logger.warning("Can't finish — stack empty")
        return False

    close_top_layer_msgboxes()

    closing_activity, closing_screen, _, _ = screen_stack[-1]
    transition_ms = getattr(closing_activity, "screen_transition_ms", _DEFAULT_TRANSITION_MS)
    picture = None
    if transition_ms and closing_screen and closing_screen == lv.screen_active():
        try:
            picture = _snapshot_for_slide(closing_screen)
        except Exception as e:
            logger.warning("finish_current_activity: no picture for the slide: %s", e)

    remove_and_stop_current_activity()

    if picture is not None and _orphan_screen is not None and _orphan_screen == closing_screen:
        try:
            _show_slide_picture(closing_screen, picture)
        except Exception as e:
            logger.warning("finish_current_activity: could not show the slide picture: %s", e)

    # Load previous
    prev_activity, prev_screen, prev_focusgroup, prev_focused = screen_stack[-1]
    if __debug__: logger.debug("finish_current_activity got %s, %s, %s, %s", prev_activity, prev_screen, prev_focusgroup, prev_focused)
    # auto_del below deletes the screen just popped, so it is no longer orphaned.
    _orphan_screen = None
    animation = lv.SCREEN_LOAD_ANIM.OVER_RIGHT if transition_ms else lv.SCREEN_LOAD_ANIM.NONE
    lv.screen_load_anim(prev_screen, animation, transition_ms or 0, 0, True)
    _drop_keys_pressed_on_the_previous_screen()

    default_group = lv.group_get_default()
    if default_group:
        from .focus import move_focusgroup_objects
        move_focusgroup_objects(prev_focusgroup, default_group)
        if prev_focused is not None:
            try:
                lv.group_focus_obj(prev_focused)
            except lv.LvReferenceError:
                pass

    _set_activity_wake_lock(prev_activity, True)
    if prev_activity:
        prev_activity.onResume(prev_screen)

    if len(screen_stack) == 1:
        open_bar()
        # Only the launcher is left. Drop the app fonts from the cache, so
        # the GC can reclaim them. A font that app code still holds stays
        # alive until that code is gone too.
        FontManager._clear_cache()

    return True


def back_screen():
    global screen_stack
    if InputManager.is_back_screen_disabled():
        cb = InputManager._back_screen_cb
        if cb:
            cb()
        return False

    from . import topmenu
    if topmenu.drawer_open:
        close_drawer()
        return True

    if len(screen_stack) <= 1:
        logger.info("Can't go back — stack empty")
        return False

    current_activity, current_screen, _, _ = screen_stack[-1]
    if current_activity and current_activity.onBackPressed(current_screen):
        return True

    return finish_current_activity()
