"""Transparent overlay that swallows the input which wakes a dark screen."""

import logging

import lvgl as lv

logger = logging.getLogger(__name__)

_overlay = None
_previous_focus = None
_press_active = False
_in_event = False
_pending_delete = False


def is_visible():
    return _overlay is not None


def show():
    global _overlay, _previous_focus, _press_active, _in_event, _pending_delete
    if _overlay is not None:
        return True
    try:
        if lv.display_get_default() is None:
            return False
        layer = lv.layer_top()
    except Exception:
        return False
    if layer is None:
        return False
    _press_active = False
    _in_event = False
    _pending_delete = False
    overlay = lv.obj(layer)
    overlay.set_size(lv.pct(100), lv.pct(100))
    overlay.set_pos(0, 0)
    overlay.set_style_bg_opa(lv.OPA.TRANSP, lv.PART.MAIN)
    overlay.set_style_border_width(0, lv.PART.MAIN)
    overlay.set_style_radius(0, lv.PART.MAIN)
    overlay.set_style_pad_all(0, lv.PART.MAIN)
    overlay.set_scrollbar_mode(lv.SCROLLBAR_MODE.OFF)
    overlay.remove_flag(lv.obj.FLAG.SCROLLABLE)
    overlay.add_flag(lv.obj.FLAG.CLICKABLE)
    overlay.add_event_cb(_on_pressed, lv.EVENT.PRESSED, None)
    overlay.add_event_cb(_on_released, lv.EVENT.RELEASED, None)
    overlay.add_event_cb(_on_press_lost, lv.EVENT.PRESS_LOST, None)
    overlay.add_event_cb(_on_key, lv.EVENT.KEY, None)
    group = lv.group_get_default()
    _previous_focus = None
    if group is not None:
        try:
            _previous_focus = group.get_focused()
        except Exception:
            _previous_focus = None
        try:
            group.add_obj(overlay)
            lv.group_focus_obj(overlay)
        except Exception:
            pass
    _overlay = overlay
    return True


def hide():
    global _pending_delete
    if _overlay is None:
        return
    _restore_focus()
    if _press_active or _in_event:
        _pending_delete = True
        if not _press_active:
            try:
                lv.async_call(_delete_pending, None)
            except Exception:
                pass
        return
    _delete_overlay()


def _restore_focus():
    global _previous_focus
    overlay = _overlay
    group = lv.group_get_default()
    if group is not None and overlay is not None:
        try:
            group.remove_obj(overlay)
        except Exception:
            pass
    previous = _previous_focus
    _previous_focus = None
    if group is not None and previous is not None:
        try:
            lv.group_focus_obj(previous)
        except Exception:
            pass


def _delete_overlay():
    global _overlay, _previous_focus, _press_active, _pending_delete
    overlay = _overlay
    _overlay = None
    _previous_focus = None
    _press_active = False
    _pending_delete = False
    if overlay is not None:
        try:
            overlay.delete()
        except Exception:
            pass


def _delete_pending(_=None):
    if _pending_delete and _overlay is not None:
        _delete_overlay()


def _wait_release():
    indev = lv.indev_active()
    if indev is not None:
        try:
            indev.wait_release()
        except Exception:
            pass


def _on_pressed(event):
    global _press_active
    from ..power_manager import PowerManager
    if PowerManager.get_state() != PowerManager.STATE_OFF:
        return
    if not PowerManager.is_wake_source_enabled(PowerManager.WAKE_TOUCH):
        _wait_release()
        return
    _press_active = True
    _wait_release()
    PowerManager.wake()


def _on_released(event):
    global _press_active
    _press_active = False
    if _pending_delete:
        _delete_overlay()


def _on_press_lost(event):
    global _press_active
    _press_active = False
    if _pending_delete:
        _delete_overlay()


def _on_key(event):
    global _in_event
    _in_event = True
    try:
        _wait_release()
        from ..power_manager import PowerManager
        PowerManager.wake()
    finally:
        _in_event = False
