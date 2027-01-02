"""Input helpers for native-game activities.

Both patterns exist because the same game has to work on a keyboard, a touch
panel and a badge keypad, and the events those produce differ in one important
way: a keypad reports presses (and repeats) but **no releases**, while a
pointer reports both edges. A game that wants "hold left to turn" therefore
needs two different rules for the same key, which is what ``KeyHolds`` encodes.

``ThumbZones`` is the handheld layout: a joystick anchored under the left thumb
and action bands under the right. The zones are in the *game's* frame, not the
panel's, so they still work when the engine rotated the picture for a portrait
panel - see ``NativeActivity.to_game()``. Every finger keeps its own state, so a
left thumb can hold a direction while the right thumb fires.

``TouchFingers`` is what makes that possible on a panel that reports more than
one point: LVGL's pointer device only ever shows one of them, so a game that
wants both thumbs reads the driver's own points instead.
"""

import time

from .multitouch import (
    MultiTouchGesture, find_touch_indev, read_touches)

# A keypad press is released after this long unless the input repeats it.
HOLD_MS = 180
# The shortest time a key may stay down when the hardware reports its real
# state. A tap has to outlive one engine tic or the engine drains the press and
# the release before it builds the tic's input, so a very quick tap would do
# nothing. One frame is ~50 ms at Doom's measured rate; 60 ms covers a tic at
# the 35 fps the loop asks for.
MIN_HOLD_MS = 60
# A pointer that lands on the joystick and lifts within this window has not
# dragged anywhere; a caller can use that as a tap.
TAP_MS = 450
# How far a finger travels to move a menu one row, in logical pixels. A Doom
# menu row is 16 px apart, but one row per 16 px of travel crossed the list
# twice as fast as a thumb expected on a loaded badge, so the default is two
# drawn rows per step. Deliberately not the drawn row height: the touch target
# and the text row are different distances, and the playtest tuning is about
# how much finger travel feels like one row.
MENU_SWIPE_STEP = 32


# Who is holding a key: a finger (press/release, both edges), one physical
# button (its own LVGL key), or a tap that releases itself after a deadline.
TOUCH_SOURCE = "touch"


class KeyHolds:
    """Presses with lifetimes, for engines that want both edges.

    ``send(code, pressed)`` is the app's key sink. A key is either *held* (a
    pointer is still down) or *timed* (a keypad press that has to be released
    after a deadline because no release will ever arrive). LVGL never delivers
    a key release, so the deadline is what a keypad-only board has.

    ``source`` is the escape hatch from timers: a callable returning the keys
    the hardware says are down right now, or None when no device can report it
    (``InputManager.held_keys``). A held key that carries its physical key as
    ``source_key`` is then refreshed while it is in that container and released
    one frame after it leaves, instead of living on a 180 ms deadline that ends
    before the keypad's first repeat arrives.

    One key can be held by more than one source at once - a touch band and a
    physical button both mean fire on a one-button pad. Each source gets its
    own entry, and the engine sees the release only when the last one lets go,
    so lifting a thumb does not cancel a trigger the player is still holding.
    """

    def __init__(self, send, hold_ms=HOLD_MS, source=None):
        self._send = send
        self.hold_ms = hold_ms
        self.min_hold_ms = MIN_HOLD_MS
        self.source = source
        # engine code -> {source: [deadline, source_key, pressed_at]}
        self._held = {}
        self._taps = 0

    def held(self):
        return self._held

    def is_held(self, code):
        return bool(self._held.get(code))

    def hold(self, code, source_key=None, source=None):
        """Press for ``hold_ms`` unless refreshed: a keypad reports presses only.

        ``source_key`` is the key as the hardware reports it, when that differs
        from the engine code (``ord("B")`` fires, ``KEY_FIRE`` is the engine's
        name for it). It is what :attr:`source` is asked about, and it is also
        the source: two keys that map to one action stay independent.
        """
        if source is None:
            source = source_key if source_key is not None else TOUCH_SOURCE
        entries = self._held.get(code)
        first = entries is None
        if first:
            entries = self._held[code] = {}
        entry = entries.get(source)
        now = time.ticks_ms()
        deadline = time.ticks_add(now, self.hold_ms)
        if entry is None:
            entries[source] = [deadline, source_key, now]
        else:
            entry[0] = deadline
            if source_key is not None:
                entry[1] = source_key
        if first:
            self._send(code, True)

    def press(self, code, source=TOUCH_SOURCE):
        """Press and keep down until :meth:`release`: a pointer reports both edges."""
        entries = self._held.get(code)
        if entries is None:
            entries = self._held[code] = {}
            self._send(code, True)
        entries[source] = [None, None, time.ticks_ms()]

    def tap(self, code):
        """Press and release at once: an event-driven action (a menu select)."""
        self._send(code, True)
        self._send(code, False)

    def tap_held(self, code, hold_ms=None):
        """Press now, release after ``hold_ms`` (one engine tic by default).

        The other half of :meth:`tap`. An engine that samples its keys once a
        tic - Duke's menu and next-weapon actions read ``KB_KeyDown`` in
        ``getinput`` - sees nothing at all when the press and the release
        arrive in the same frame, because both are drained before the tic is
        built. Keeping the key down for one tic makes the edge visible without
        the repeat a plain :meth:`hold` would cause.
        """
        if hold_ms is None:
            hold_ms = self.min_hold_ms
        now = time.ticks_ms()
        entries = self._held.get(code)
        if entries is None:
            entries = self._held[code] = {}
            self._send(code, True)
        # Every tap is its own source: two overlapping taps on one key must not
        # share the deadline, or the earlier release would cancel the later one.
        self._taps += 1
        entries[("tap", self._taps)] = [
            time.ticks_add(now, hold_ms), None, now]

    def release(self, code, source=TOUCH_SOURCE):
        entries = self._held.get(code)
        if entries is None:
            return
        if entries.pop(source, None) is not None and not entries:
            del self._held[code]
            self._send(code, False)

    def release_all(self):
        for code in list(self._held):
            self._send(code, False)
        self._held = {}

    def tick(self, now):
        down = self.source() if self.source is not None else None
        for code, entries in list(self._held.items()):
            for source, entry in list(entries.items()):
                deadline, source_key, pressed_at = entry
                if source_key is not None and down is not None:
                    if source_key in down:
                        entry[0] = time.ticks_add(now, self.hold_ms)
                        continue
                    # The hardware says it is up. Keep it just long enough for
                    # an engine tic to see it, then let the deadline below
                    # release it.
                    deadline = time.ticks_add(pressed_at, self.min_hold_ms)
                    entry[0] = deadline
                    if time.ticks_diff(now, deadline) < 0:
                        continue
                if deadline is not None and time.ticks_diff(now, deadline) >= 0:
                    del entries[source]
            if not entries:
                del self._held[code]
                self._send(code, False)


class TouchFingers:
    """Every finger a multi-point panel reports, as press/move/release events.

    LVGL's pointer device is single-point on purpose: when a second finger
    lands, the driver reports the whole panel as released so that a pinch
    cannot click the widget under it. That is the right rule for the UI, but it
    means a game cannot wait for LVGL events if it wants two thumbs at once.
    This reads the driver's own points instead.

    ``poll()`` returns ``[(finger, phase, x, y), ...]`` where the phase is
    ``PRESSED``, ``MOVING`` or ``RELEASED`` and the point is in logical panel
    coordinates. A finger number stays the same for as long as the finger is
    down, which is what lets a caller keep one control state per thumb.
    """

    PRESSED = "pressed"
    MOVING = "moving"
    RELEASED = "released"

    def __init__(self, indev=None):
        self.indev = indev if indev is not None else find_touch_indev()
        self._down = {}
        self._next_finger = 0

    @property
    def available(self):
        """True when the panel can report more than one point."""
        return self.indev is not None

    def reset(self):
        """Forget the fingers that were down; the next poll starts clean."""
        self._down = {}
        self._next_finger = 0

    def poll(self, points=None):
        if self.indev is None:
            return []
        if points is None:
            points = read_touches(self.indev)
        points = list(points)
        # Follow the thumbs, not the record numbers. A panel may report its
        # points in touch order (the FT6x36 does), so a new finger can take
        # the first record and push a held one down a slot; pairing each point
        # with the nearest finger that was down keeps the joystick under the
        # thumb that is holding it.
        matched = self._assign(points)

        events = []
        taken = set(matched.values())
        free = {finger: point for finger, point in self._down.items()
                if finger not in taken}
        down = {}
        for index, (point_id, x, y) in enumerate(points):
            if index in matched:
                finger = matched[index]
                previous = self._down[finger]
            else:
                # A finger that was not down: keep the record's own number
                # when nothing else is using it, so a stable driver gives the
                # same number to the same finger on every poll.
                previous = None
                if (point_id is not None and point_id not in taken
                        and point_id not in self._down):
                    finger = point_id
                else:
                    finger = self._allocate(taken, free, down)
                taken.add(finger)
            if previous is None:
                events.append((finger, self.PRESSED, x, y))
            elif (x, y) != previous:
                events.append((finger, self.MOVING, x, y))
            down[finger] = (x, y)

        for finger, (x, y) in free.items():
            events.append((finger, self.RELEASED, x, y))

        self._down = down
        return events

    def _assign(self, points):
        """Pair every point with the finger that was down nearest to it.

        Greedy by distance: a thumb is the closest thing to where it was. The
        record's number only breaks a tie, so a driver whose numbers are
        stable is unaffected and one whose numbers move around (the FT6x36
        swaps its two records arbitrarily) still follows the fingers.
        """
        if not self._down:
            return {}
        pairs = []
        for finger, (old_x, old_y) in self._down.items():
            for index, (point_id, x, y) in enumerate(points):
                distance = (x - old_x) ** 2 + (y - old_y) ** 2
                if point_id == finger:
                    distance -= 1
                pairs.append((distance, finger, index))
        pairs.sort()
        matched = {}
        used_fingers = set()
        used_points = set()
        for _distance, finger, index in pairs:
            if finger in used_fingers or index in used_points:
                continue
            matched[index] = finger
            used_fingers.add(finger)
            used_points.add(index)
        return matched

    def _allocate(self, taken, free, down):
        finger = self._next_finger
        while finger in taken or finger in free or finger in down:
            finger += 1
        self._next_finger = finger + 1
        return finger


class TouchMonitor:
    """One activity's view of a multi-point panel: fingers and gesture.

    Both views come from the same poll, so an app that wants a pinch zoom *and*
    two thumbs does not run two pollers over one device at different rates. An
    activity with a frame loop polls this there (``NativeActivity`` does); one
    without drives it from a timer (Image View does).
    """

    def __init__(self, indev=None):
        self.fingers = TouchFingers(indev)
        self.gesture = MultiTouchGesture(self.fingers.indev)
        self.events = []

    @property
    def indev(self):
        return self.fingers.indev

    @property
    def available(self):
        return self.fingers.available

    def poll(self):
        """Read the panel once; returns the finger events of this poll."""
        if self.fingers.indev is None:
            return []
        points = read_touches(self.fingers.indev)
        self.events = self.fingers.poll(points)
        self.gesture.poll(points)
        return self.events

    def reset(self):
        self.fingers.reset()
        self.gesture.reset()
        self.events = []


class _FingerState:
    """Where one finger is and which direction keys it holds."""

    __slots__ = ("zone", "anchor", "horizontal", "vertical", "direction_sent")

    def __init__(self):
        self.zone = None
        self.anchor = None
        self.horizontal = 0
        self.vertical = 0
        # True once this touch has asked for any direction. A release with no
        # MOVING sample before it (a quick swipe, sampled once per frame)
        # would otherwise be lost, because a press alone asks for nothing.
        self.direction_sent = False


class ThumbZones:
    """A joystick under the left thumb and three action bands under the right.

    The layout is in the game's frame (``game_width`` x ``game_height``): the
    left half is the joystick, anchored where the thumb lands, and the right
    half is split into menu / use / fire bands. Coordinates go through
    ``NativeActivity.to_game()`` first.

    Each finger keeps its own state, so the two thumbs are independent: the
    left one can hold a direction while the right one holds fire. Only one
    finger can own the joystick (two would fight over the same two keys).

    ``keys`` is a dict with ``left``, ``right``, ``up``, ``down``, ``menu``,
    ``use`` and ``fire`` engine key codes.
    """

    STICK_WIDTH = 160
    MENU_BOTTOM = 60
    USE_BOTTOM = 120
    STICK_DEADZONE = 10

    def __init__(self, keys, hold=None, stick_width=STICK_WIDTH,
                 menu_bottom=MENU_BOTTOM, use_bottom=USE_BOTTOM,
                 deadzone=STICK_DEADZONE):
        self.keys = keys
        self.hold = hold
        self.stick_width = stick_width
        self.menu_bottom = menu_bottom
        self.use_bottom = use_bottom
        self.deadzone = deadzone
        self._fingers = {}
        self._band_fingers = {}

    def zone(self, finger=0):
        """The zone ``finger`` is in, or None."""
        state = self._fingers.get(finger)
        return state.zone if state is not None else None

    def pressed(self, sx, sy, finger=0):
        """A finger went down at a point in the game's frame.

        Returns the zone it landed in, or None when it is ignored (a second
        finger on a zone that already has an owner).
        """
        hold = self.hold
        state = self._fingers.get(finger)
        if state is None:
            state = self._fingers[finger] = _FingerState()
        if sx < self.stick_width:
            if not self._claim("stick", finger):
                state.zone = None
                return None
            # Anchored, not a fixed pad: any touch on the left half starts a
            # turn, so the thumb does not have to hit a target.
            state.zone = "stick"
            state.anchor = (sx, sy)
        elif sy < self.menu_bottom:
            if not self._claim("menu", finger):
                state.zone = None
                return None
            state.zone = "menu"
            hold.tap(self.keys["menu"])
        elif sy < self.use_bottom:
            if not self._claim("use", finger):
                state.zone = None
                return None
            state.zone = "use"
            hold.press(self.keys["use"])
        else:
            if not self._claim("fire", finger):
                state.zone = None
                return None
            state.zone = "fire"
            hold.press(self.keys["fire"])
        return state.zone

    def moving(self, sx, sy, finger=0):
        """A finger moved while down."""
        state = self._fingers.get(finger)
        if state is None or state.zone != "stick" or state.anchor is None:
            return
        horizontal, vertical = self._direction(state, sx, sy)
        self._apply(state, horizontal, vertical)

    def released(self, sx, sy, finger=0):
        """A finger lifted; returns the zone it was in, or None.

        A quick swipe can be sampled as PRESSED and then RELEASED with no
        MOVING in between, when the frame loop is slower than the gesture. The
        release point is then the only evidence of where the thumb went, so a
        touch that never asked for a direction gets one from it.
        """
        state = self._fingers.get(finger)
        if state is None:
            return None
        if state.zone == "stick":
            self._release_stick(state, sx, sy)
        del self._fingers[finger]
        if state.zone is not None and self._band_fingers.get(state.zone) == finger:
            del self._band_fingers[state.zone]
        if state.zone == "use":
            self.hold.release(self.keys["use"])
        elif state.zone == "fire":
            self.hold.release(self.keys["fire"])
        return state.zone

    def reset(self):
        """Let go of every zone and forget the fingers that owned them."""
        for finger in list(self._fingers):
            self.released(None, None, finger)
        self._fingers = {}
        self._band_fingers = {}

    def _direction(self, state, sx, sy):
        """The direction keys a point asks for, relative to the anchor."""
        horizontal = 0
        if sx < state.anchor[0] - self.deadzone:
            horizontal = self.keys["left"]
        elif sx > state.anchor[0] + self.deadzone:
            horizontal = self.keys["right"]
        vertical = 0
        if sy < state.anchor[1] - self.deadzone:
            vertical = self.keys["up"]
        elif sy > state.anchor[1] + self.deadzone:
            vertical = self.keys["down"]
        return horizontal, vertical

    def _release_stick(self, state, sx, sy):
        """End a stick touch, giving a quick swipe the direction it never sent.

        The one-shot is a dominant axis only: a diagonal quick swipe must move
        one menu row, not two at once.
        """
        if sx is not None and sy is not None and not state.direction_sent:
            horizontal, vertical = self._direction(state, sx, sy)
            if horizontal or vertical:
                dx = sx - state.anchor[0]
                dy = sy - state.anchor[1]
                if horizontal and vertical:
                    code = horizontal if abs(dx) >= abs(dy) else vertical
                else:
                    code = horizontal or vertical
                self.hold.tap_held(code)
                state.direction_sent = True
        self._apply(state, 0, 0)

    def _claim(self, zone, finger):
        """Give a zone to the first finger that landed in it.

        Two fingers in one band would otherwise share a key: the first one to
        lift would release it for both. The joystick has the same rule, and it
        is also what stops a second finger from turning the same stick.
        """
        owner = self._band_fingers.get(zone)
        if owner is not None and owner != finger:
            return False
        self._band_fingers[zone] = finger
        return True

    def _apply(self, state, horizontal, vertical):
        hold = self.hold
        for code in (state.horizontal, state.vertical):
            if code and code != horizontal and code != vertical:
                hold.release(code)
        if horizontal and horizontal != state.horizontal:
            hold.press(horizontal)
        if vertical and vertical != state.vertical:
            hold.press(vertical)
        state.horizontal = horizontal
        state.vertical = vertical
        if horizontal or vertical:
            state.direction_sent = True


class MenuSwipe:
    """Finger travel as menu-row steps: no timer, no inertia, no flick.

    A menu that follows the finger needs the *accumulated* movement, not the
    direction it started in: one long swipe must cross as many rows as it
    travelled, and lifting the finger must stop it at once. Each call returns
    the signed number of rows the movement since the last call crossed
    (positive is down, matching the y axis), and the leftover travel carries
    over, so splitting the same movement across more frames does not change the
    count.

    Reversing while the finger is still down drops the old accumulator instead
    of spending the new direction cancelling it: a finger that moved down 12 px
    and then up 12 px responds on the first few pixels up, rather than after
    24 px of travel.
    """

    def __init__(self, step=MENU_SWIPE_STEP):
        self.step = step
        self._track = {}

    def pressed(self, finger, y):
        """Start following a finger that landed at ``y``."""
        self._track[finger] = [y, 0, False]

    def moving(self, finger, y):
        """Feed the finger's new position; returns the rows it crossed."""
        track = self._track.get(finger)
        if track is None:
            return 0
        steps = self._advance(track, y)
        if steps:
            track[2] = True
        return steps

    def released(self, finger, y):
        """Feed the release position; returns ``(steps, scrolled)``.

        ``scrolled`` is True when the gesture moved the list at any point
        (including this final movement), which is what tells a caller that the
        touch was a swipe and must not also activate the row under it.
        """
        track = self._track.pop(finger, None)
        if track is None:
            return 0, False
        steps = self._advance(track, y)
        if steps:
            track[2] = True
        return steps, track[2]

    def scrolled(self, finger=0):
        """True when the gesture has already moved the list by a row."""
        track = self._track.get(finger)
        return bool(track and track[2])

    def reset(self):
        self._track = {}

    def _advance(self, track, y):
        last, travel = track[0], track[1]
        delta = y - last
        track[0] = y
        if travel and delta and ((travel > 0) != (delta > 0)):
            travel = 0
        travel += delta
        steps = 0
        while travel >= self.step:
            steps += 1
            travel -= self.step
        while travel <= -self.step:
            steps -= 1
            travel += self.step
        track[1] = travel
        return steps
