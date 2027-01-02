# lib/mpos/ui/input_manager.py
"""
InputManager - Framework for managing input device interactions.

Provides a clean API for accessing input device data like pointer/touch coordinates,
focus management, and input device registration.
All methods are class methods, so no instance creation is needed.
"""

import logging
import lvgl as lv

logger = logging.getLogger(__name__)


class InputManager:
    """
    Input manager singleton for handling input device interactions.
    
    Provides static/class methods for accessing input device properties and data.
    """
    
    _registered_indevs = []  # List of registered input devices

    # The keys the board's buttons and keypads can send, as declared by the
    # board that registered them. None until a board declares anything: an app
    # then keeps its default key map, because it cannot tell which button a
    # board has.
    _button_keys = None

    _has_haptic_feedback = False

    _back_screen_disabled = False
    _drawer_open_disabled = False
    _back_screen_cb = None
    _drawer_open_cb = None

    @classmethod
    def set_back_screen_disabled(cls, disabled, cb=None):
        cls._back_screen_disabled = disabled
        cls._back_screen_cb = cb

    @classmethod
    def is_back_screen_disabled(cls):
        return cls._back_screen_disabled

    @classmethod
    def set_drawer_open_disabled(cls, disabled, cb=None):
        cls._drawer_open_disabled = disabled
        cls._drawer_open_cb = cb

    @classmethod
    def is_drawer_open_disabled(cls):
        return cls._drawer_open_disabled

    
    @classmethod
    def register_indev(cls, indev, button_keys=None):
        """
        Register an input device for later querying.
        Called by board initialization code.
        
        Parameters:
        - indev: LVGL input device object
        - button_keys: the keys this device's buttons send, when the board can
          say. A game uses it to pick a control from what the hardware offers
          instead of assuming a badge layout.
        """
        if indev and indev not in cls._registered_indevs:
            cls._registered_indevs.append(indev)
        if button_keys is not None:
            keys = cls._button_keys or ()
            for key in button_keys:
                if key not in keys:
                    keys = keys + (key,)
            cls._button_keys = keys

    @classmethod
    def button_keys(cls):
        """The keys the board's buttons can send, or None when undeclared.

        Every board that has a keypad registers its buttons' keys, so a game
        can ask "does this pad have a fire button?" instead of mapping one
        board's letters onto another's. A board that registered nothing keeps
        the old meaning: unknown, so the app does not change its controls.
        """
        return cls._button_keys
    
    @classmethod
    def unregister_indev(cls, indev):
        """
        Unregister an input device.
        
        Parameters:
        - indev: LVGL input device object to remove
        """
        if indev in cls._registered_indevs:
            indev.enable(False)
            cls._registered_indevs.remove(indev)
    
    @classmethod
    def list_indevs(cls):
        """
        Get list of all registered input devices.
        
        Returns: list of LVGL input device objects
        """
        return cls._registered_indevs
    
    @classmethod
    def held_keys(cls):
        """The keys the hardware reports as down right now, or None.

        LVGL only delivers key *presses*: for anything but ENTER it sends no
        release event at all, so a game can only guess with a timer how long a
        key is held. Some keypad drivers can do better because they already
        track the physical state (the fri3d 2026 expander reads it to synthesize
        its own repeats, the communicator keyboard has the HID report). Those
        implement ``held_keys()`` and this collects them.

        A keypad that keeps reporting PRESSED while a button is down needs no
        method of its own: the last state LVGL read is the answer. A driver
        with ``held_keys()`` is trusted instead, because it may synthesize
        press/release pairs and then look released to LVGL a moment later.

        Returns None when no registered device can report it; a caller then has
        to keep its timed holds. An empty tuple means every device that can
        report says nothing is down.
        """
        down = None
        for indev in cls._registered_indevs:
            getter = getattr(indev, "held_keys", None)
            if getter is not None:
                keys = getter()
                if keys is None:
                    continue
            else:
                if indev.get_type() != lv.INDEV_TYPE.KEYPAD:
                    continue
                keys = ((indev.get_key(),)
                        if indev.get_state() == lv.INDEV_STATE.PRESSED else ())
            down = keys if down is None else down + tuple(keys)
        return down

    @classmethod
    def has_indev_type(cls, indev_type):
        """
        Check if any registered input device has the specified type.
        
        Parameters:
        - indev_type: LVGL input device type (e.g., lv.INDEV_TYPE.KEYPAD)
        
        Returns: bool - True if device type is available
        """
        for indev in cls._registered_indevs:
            if indev.get_type() == indev_type:
                return True
        return False
    
    @classmethod
    def has_pointer(cls):
        """Check if any registered input device is a pointer/touch device."""
        return cls.has_indev_type(lv.INDEV_TYPE.POINTER)

    @classmethod
    def has_haptic_feedback(cls):
        return cls._has_haptic_feedback

    @classmethod
    def set_touch_feedback_cb(cls, cb):
        """Attach cb(event) to every registered pointer indev on LV_EVENT_CLICKED.

        LVGL sends CLICKED on touch release only when the press did not scroll a
        scrollable parent, so cb fires on taps but not on swipes that scroll.
        Whether to act is the callback's own decision. It can read a preference
        on each call. Call once at boot. A second call registers cb again.
        """
        for indev in cls._registered_indevs:
            try:
                if indev.get_type() == lv.INDEV_TYPE.POINTER and hasattr(indev, "add_event_cb"):
                    indev.add_event_cb(cb, lv.EVENT.CLICKED, None)
            except Exception as e:
                logger.error("set_touch_feedback_cb: %s", e)
        cls._has_haptic_feedback = True

    @classmethod
    def pointer_xy(cls):
        """Get current pointer/touch coordinates."""
        indev = lv.indev_active()
        if indev:
            p = lv.point_t()
            indev.get_point(p)
            return p.x, p.y
        return -1, -1
    
    @classmethod
    def emulate_focus_obj(cls, focusgroup, target):
        """
        Deprecated compatibility shim.

        Use lv.group_focus_obj(target) directly.
        """
        if not target:
            logger.warning("emulate_focus_obj needs a target, returning...")
            return

        logger.warning(
            "emulate_focus_obj() is deprecated and unnecessary. "
            "Use lv.group_focus_obj(target) directly."
        )

        lv.group_focus_obj(target)
