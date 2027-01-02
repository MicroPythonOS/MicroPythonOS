"""Tests for the two-thumb input path.

``TouchFingers`` turns the points a multi-point panel reports into events with
a stable finger number, and ``ThumbZones`` keeps one control state per finger
so a left thumb can walk while the right one fires.
"""

import time
import unittest

import lvgl as lv

from mpos.ui.input_manager import InputManager
from mpos.ui.native_input import (
    MENU_SWIPE_STEP, TOUCH_SOURCE, KeyHolds, MenuSwipe, ThumbZones,
    TouchFingers, TouchMonitor)

KEYS = {
    "left": 1, "right": 2, "up": 3, "down": 4,
    "menu": 5, "use": 6, "fire": 7,
}


class FakePanel:
    """A pointer device that reports every point, like the GT911/FT6x36."""

    def __init__(self, touches=(), rotation=0, width=240, height=320):
        self.touches = list(touches)
        self.rotation = rotation
        self.width = width
        self.height = height

    def get_touches(self):
        return self.touches

    def get_rotation(self):
        return self.rotation

    def get_width(self):
        return self.width

    def get_height(self):
        return self.height


class TestTouchFingers(unittest.TestCase):

    def setUp(self):
        self.panel = FakePanel()
        self.touches = TouchFingers(self.panel)

    def test_there_is_nothing_to_poll_without_a_multi_point_panel(self):
        idle = TouchFingers(FakePanel())
        # A single-touch controller and the SDL mouse have no get_touches().
        idle.indev = None
        self.assertFalse(idle.available)
        self.assertEqual(idle.poll(), [])

    def test_every_finger_is_pressed_in_one_poll(self):
        self.panel.touches = [(None, 30, 100), (None, 220, 180)]
        events = self.touches.poll()
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0][1:], (TouchFingers.PRESSED, 30, 100))
        self.assertEqual(events[1][1:], (TouchFingers.PRESSED, 220, 180))
        self.assertNotEqual(events[0][0], events[1][0])

    def test_a_finger_keeps_its_number_while_it_stays_down(self):
        self.panel.touches = [(None, 30, 100), (None, 220, 180)]
        first = self.touches.poll()
        left, right = first[0][0], first[1][0]

        # The driver lists the points in whatever order it read them; identity
        # comes from where they were, not from the list position.
        self.panel.touches = [(None, 224, 180), (None, 34, 100)]
        events = self.touches.poll()
        self.assertEqual(
            [(finger, phase) for finger, phase, _, _ in events],
            [(right, TouchFingers.MOVING), (left, TouchFingers.MOVING)])
        self.assertEqual(events[0][2:], (224, 180))
        self.assertEqual(events[1][2:], (34, 100))

    def test_a_still_finger_sends_nothing(self):
        self.panel.touches = [(None, 30, 100)]
        self.touches.poll()
        self.assertEqual(self.touches.poll(), [])

    def test_only_the_finger_that_lifted_is_released(self):
        self.panel.touches = [(None, 30, 100), (None, 220, 180)]
        left, right = [event[0] for event in self.touches.poll()]

        self.panel.touches = [(None, 30, 100)]
        events = self.touches.poll()
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0][0], right)
        self.assertEqual(events[0][1], TouchFingers.RELEASED)
        self.assertEqual(events[0][2:], (220, 180))

        self.panel.touches = []
        self.assertEqual(self.touches.poll()[0][0], left)

    def test_a_real_point_number_is_used_when_the_driver_has_one(self):
        self.panel.touches = [(4, 30, 100), (9, 220, 180)]
        self.assertEqual(
            [event[0] for event in self.touches.poll()], [4, 9])
        self.panel.touches = [(9, 220, 180)]
        events = self.touches.poll()
        self.assertEqual(events, [(4, TouchFingers.RELEASED, 30, 100)])

    def test_a_held_finger_keeps_its_thumb_when_the_records_are_reordered(self):
        # The FT6x36 numbers its records by touch order, so the thumb that is
        # already down moves to slot 1 when the other one lands. The finger
        # that walks must stay the walking finger: only the new one presses.
        self.panel.touches = [(0, 30, 120)]
        self.assertEqual(
            self.touches.poll(), [(0, TouchFingers.PRESSED, 30, 120)])

        self.panel.touches = [(0, 220, 175), (1, 30, 120)]
        self.assertEqual(
            self.touches.poll(), [(1, TouchFingers.PRESSED, 220, 175)])

        # Lifting the new finger releases slot 1, not the walking thumb.
        self.panel.touches = [(0, 30, 120)]
        self.assertEqual(
            self.touches.poll(), [(1, TouchFingers.RELEASED, 220, 175)])

    def test_one_fast_finger_is_not_mistaken_for_a_reordered_panel(self):
        self.panel.touches = [(0, 30, 120)]
        self.touches.poll()
        self.panel.touches = [(0, 200, 120)]
        self.assertEqual(
            self.touches.poll(), [(0, TouchFingers.MOVING, 200, 120)])

    def test_a_reordered_finger_keeps_its_number_while_it_moves(self):
        self.panel.touches = [(0, 30, 120)]
        self.touches.poll()
        # The second finger lands and takes the first record.
        self.panel.touches = [(0, 220, 175), (1, 30, 120)]
        self.touches.poll()
        # The held thumb walks, and the panel still puts the new finger first.
        self.panel.touches = [(0, 220, 175), (1, 110, 120)]
        self.assertEqual(
            self.touches.poll(), [(0, TouchFingers.MOVING, 110, 120)])

    def test_the_display_rotation_is_applied(self):
        # A 90 degree display turns the panel's (x, y) into (299 - y, x).
        self.panel.rotation = 1
        self.panel.width = 320
        self.panel.height = 240
        self.panel.touches = [(None, 10, 20)]
        self.assertEqual(
            self.touches.poll(), [(0, TouchFingers.PRESSED, 299, 10)])

    def test_reset_makes_the_next_poll_a_press(self):
        self.panel.touches = [(None, 30, 100)]
        self.touches.poll()
        self.touches.reset()
        events = self.touches.poll()
        self.assertEqual(events[0][1], TouchFingers.PRESSED)


class TestTouchMonitor(unittest.TestCase):

    def test_the_fingers_and_the_gesture_come_from_one_poll(self):
        monitor = TouchMonitor(FakePanel([(None, 30, 100), (None, 220, 180)]))
        events = monitor.poll()
        self.assertEqual(len(events), 2)
        self.assertEqual(monitor.gesture.fingers, 2)
        self.assertTrue(monitor.gesture.active)

    def test_one_finger_is_not_a_gesture(self):
        monitor = TouchMonitor(FakePanel([(None, 30, 100)]))
        self.assertEqual(len(monitor.poll()), 1)
        self.assertEqual(monitor.gesture.fingers, 1)
        self.assertFalse(monitor.gesture.active)

    def test_reset_clears_both_views(self):
        monitor = TouchMonitor(FakePanel([(None, 30, 100)]))
        monitor.poll()
        monitor.reset()
        self.assertEqual(monitor.events, [])
        self.assertEqual(monitor.gesture.fingers, 0)
        self.assertEqual(len(monitor.poll()), 1, "a reset must re-press")

    def test_a_single_point_panel_has_no_monitor(self):
        monitor = TouchMonitor(FakePanel())
        monitor.fingers.indev = None
        monitor.gesture.indev = None
        self.assertFalse(monitor.available)
        self.assertEqual(monitor.poll(), [])


class TestKeyHoldsState(unittest.TestCase):
    """The keypad's real held state, when a driver can report it.

    LVGL never delivers a key release, so without a source a key lives on a
    180 ms deadline. A keypad that repeats after 400 ms therefore lets the key
    go 220 ms before the repeat could refresh it - that gap is the "repeat
    delay" a game shows.
    """

    def setUp(self):
        self.keys = []
        self.down = ()
        self.hold = KeyHolds(
            lambda code, pressed: self.keys.append((code, pressed)),
            source=lambda: self.down)

    def test_a_key_stays_down_while_the_hardware_reports_it(self):
        self.down = ("LEFT",)
        self.hold.hold(1, "LEFT")
        for _ in range(6):
            self.hold.tick(time.ticks_add(time.ticks_ms(), 1000))
        self.assertTrue(self.hold.is_held(1))
        self.assertEqual(self.keys, [(1, True)])

    def test_releasing_the_key_releases_the_engine_key(self):
        self.down = ("LEFT",)
        self.hold.hold(1, "LEFT")
        self.hold.tick(time.ticks_ms())
        self.down = ()
        self.hold.tick(time.ticks_add(time.ticks_ms(), 1000))
        self.assertFalse(self.hold.is_held(1))
        self.assertEqual(self.keys, [(1, True), (1, False)])

    def test_tapping_a_second_key_does_not_release_the_first(self):
        # Walking forward while tapping turn: the device reports both keys
        # down, so letting go of the turn must not end the walk.
        self.down = ("UP", "LEFT")
        self.hold.hold(1, "UP")
        self.hold.hold(2, "LEFT")
        for _ in range(6):
            self.hold.tick(time.ticks_add(time.ticks_ms(), 1000))
        self.assertTrue(self.hold.is_held(1))
        self.assertTrue(self.hold.is_held(2))

        self.down = ("UP",)
        for _ in range(6):
            self.hold.tick(time.ticks_add(time.ticks_ms(), 1000))
        self.assertTrue(self.hold.is_held(1), "turning released forward")
        self.assertFalse(self.hold.is_held(2))
        self.assertEqual(self.keys, [(1, True), (2, True), (2, False)])

    def test_a_quick_tap_last_long_enough_for_one_tic(self):
        self.hold.hold(1, "LEFT")
        self.down = ()
        self.hold.tick(time.ticks_ms())
        self.assertTrue(self.hold.is_held(1), "a tap must outlive one engine tic")
        self.hold.tick(time.ticks_add(time.ticks_ms(), 1000))
        self.assertFalse(self.hold.is_held(1))

    def test_a_pointer_hold_ignores_the_keypad_state(self):
        # ThumbZones presses a key without a source key; it ends on release,
        # not because the keypad reports nothing down.
        self.hold.press(1)
        self.down = ()
        self.hold.tick(time.ticks_add(time.ticks_ms(), 10000))
        self.assertTrue(self.hold.is_held(1))

    def test_without_a_source_the_deadline_still_ends_the_press(self):
        hold = KeyHolds(lambda code, pressed: self.keys.append((code, pressed)))
        hold.hold(1)
        hold.tick(time.ticks_add(time.ticks_ms(), hold.hold_ms + 1))
        self.assertFalse(hold.is_held(1))


class TestKeyHoldsTap(unittest.TestCase):
    """A menu key has to survive the tic the engine samples it in.

    ``tap()`` is for engines that act on the key *event*; an engine that reads
    its key state once a tic (Duke's ``getinput``) sees nothing when the press
    and the release are drained in the same frame.
    """

    def setUp(self):
        self.keys = []
        self.hold = KeyHolds(
            lambda code, pressed: self.keys.append((code, pressed)))

    def test_a_tap_survives_a_tick_and_then_releases(self):
        self.hold.tap_held(9)
        self.assertEqual(self.keys, [(9, True)])
        self.hold.tick(time.ticks_ms())
        self.assertTrue(self.hold.is_held(9), "the key must reach the engine tic")
        self.hold.tick(time.ticks_add(time.ticks_ms(), self.hold.min_hold_ms + 1))
        self.assertFalse(self.hold.is_held(9))
        self.assertEqual(self.keys, [(9, True), (9, False)])

    def test_a_tap_can_be_given_a_longer_hold(self):
        self.hold.tap_held(9, hold_ms=500)
        self.hold.tick(time.ticks_add(time.ticks_ms(), 100))
        self.assertTrue(self.hold.is_held(9))

    def test_an_event_tap_still_releases_at_once(self):
        self.hold.tap(9)
        self.assertEqual(self.keys, [(9, True), (9, False)])
        self.assertFalse(self.hold.is_held(9))


class TestKeyHoldSources(unittest.TestCase):
    """A thumb and a button can hold the same action at the same time.

    The touch band and a one-button pad's action button both mean fire, and
    each is released by its own hardware: lifting a thumb must not stop a
    trigger the player is still holding (or the other way round).
    """

    def setUp(self):
        self.keys = []
        self.hold = KeyHolds(
            lambda code, pressed: self.keys.append((code, pressed)))

    def test_a_lifted_thumb_does_not_cancel_a_held_button(self):
        self.hold.press(9)                # a finger on the fire band
        self.hold.hold(9, "ENTER")        # the pad's action button
        self.assertEqual(self.keys, [(9, True)])

        self.hold.release(9)              # the thumb lifts
        self.assertEqual(self.keys, [(9, True)], "the trigger let go early")
        self.assertTrue(self.hold.is_held(9))

        self.hold.tick(time.ticks_add(time.ticks_ms(), self.hold.hold_ms + 1))
        self.assertEqual(self.keys, [(9, True), (9, False)])

    def test_a_lifted_button_does_not_cancel_a_held_thumb(self):
        self.hold.press(9)
        self.hold.hold(9, "ENTER")
        self.hold.release(9, "ENTER")     # the button is let go
        self.assertEqual(self.keys, [(9, True)])
        self.assertEqual(self.hold.held()[9][TOUCH_SOURCE][0], None,
                         "the finger must stay down on its own entry")

        self.hold.release(9)              # ... and only then the finger
        self.assertEqual(self.keys, [(9, True), (9, False)])

    def test_two_buttons_on_one_action_are_released_separately(self):
        self.hold.hold(9, "ENTER")
        self.hold.hold(9, "B")
        self.hold.release(9, "ENTER")
        self.assertTrue(self.hold.is_held(9))
        self.hold.release(9, "B")
        self.assertEqual(self.keys, [(9, True), (9, False)])


class FakeKeypad:
    def __init__(self, keys=()):
        self.keys = keys

    def held_keys(self):
        return self.keys


class FakeStateKeypad:
    """A driver that keeps reporting PRESSED while a button is down."""

    def __init__(self, state, key, indev_type=None):
        self.state = state
        self.key = key
        self.indev_type = (lv.INDEV_TYPE.KEYPAD if indev_type is None
                           else indev_type)

    def get_type(self):
        return self.indev_type

    def get_state(self):
        return self.state

    def get_key(self):
        return self.key


class TestInputManagerHeldKeys(unittest.TestCase):

    def setUp(self):
        self.saved = list(InputManager._registered_indevs)

    def tearDown(self):
        InputManager._registered_indevs[:] = self.saved

    def test_none_when_no_device_can_report_it(self):
        InputManager._registered_indevs[:] = [
            FakeStateKeypad(lv.INDEV_STATE.RELEASED, lv.KEY.LEFT,
                            indev_type=lv.INDEV_TYPE.POINTER)]
        self.assertIsNone(InputManager.held_keys())

    def test_every_device_that_can_report_contributes(self):
        InputManager._registered_indevs[:] = [
            FakeStateKeypad(lv.INDEV_STATE.RELEASED, lv.KEY.LEFT,
                            indev_type=lv.INDEV_TYPE.POINTER),
            FakeKeypad(("LEFT", "ENTER")), FakeKeypad(("B",))]
        self.assertEqual(
            InputManager.held_keys(), ("LEFT", "ENTER", "B"))

    def test_a_device_with_nothing_down_is_still_authoritative(self):
        InputManager._registered_indevs[:] = [FakeKeypad(())]
        self.assertEqual(InputManager.held_keys(), ())

    def test_a_keypad_that_reports_its_state_needs_no_method(self):
        InputManager._registered_indevs[:] = [
            FakeStateKeypad(lv.INDEV_STATE.PRESSED, lv.KEY.LEFT)]
        self.assertEqual(InputManager.held_keys(), (lv.KEY.LEFT,))

    def test_a_released_keypad_contributes_nothing(self):
        InputManager._registered_indevs[:] = [
            FakeStateKeypad(lv.INDEV_STATE.RELEASED, lv.KEY.LEFT)]
        self.assertEqual(InputManager.held_keys(), ())

    def test_a_pointer_state_is_not_a_key(self):
        InputManager._registered_indevs[:] = [
            FakeStateKeypad(lv.INDEV_STATE.PRESSED, lv.KEY.LEFT,
                            indev_type=lv.INDEV_TYPE.POINTER)]
        self.assertIsNone(InputManager.held_keys())

    def test_a_drivers_own_answer_wins_over_lvgl_state(self):
        # The expander synthesizes a press/release pair for its repeats, so
        # LVGL has already seen the release while the button is still down.
        InputManager._registered_indevs[:] = [
            FakeKeypad(("B",)), FakeStateKeypad(
                lv.INDEV_STATE.RELEASED, lv.KEY.NEXT)]
        self.assertEqual(InputManager.held_keys(), ("B",))


class ThumbZonesTest(unittest.TestCase):

    def setUp(self):
        self.keys = []
        self.hold = KeyHolds(lambda code, pressed: self.keys.append(
            (code, pressed)))
        self.zones = ThumbZones(KEYS, self.hold)

    def test_a_left_thumb_walks_while_the_right_one_fires(self):
        self.assertEqual(self.zones.pressed(80, 100, 0), "stick")
        self.assertEqual(self.zones.pressed(240, 180, 1), "fire")
        self.assertEqual(self.keys, [(KEYS["fire"], True)])

        self.zones.moving(40, 100, 0)
        self.assertEqual(
            sorted(self.hold.held()), sorted([KEYS["left"], KEYS["fire"]]))

        # The directional key is the one the stick owns, not the finger that
        # last touched.
        self.assertEqual(self.zones.released(40, 100, 0), "stick")
        self.assertTrue(self.hold.is_held(KEYS["fire"]))
        self.assertFalse(self.hold.is_held(KEYS["left"]))

        self.assertEqual(self.zones.released(240, 180, 1), "fire")
        self.assertEqual(self.hold.held(), {})

    def test_the_stick_is_anchored_where_the_thumb_lands(self):
        # "Touch anywhere on the left half and drag from there": a small drag
        # in the top-left corner turns right, where a fixed centre would have
        # called it up-and-left.
        self.assertEqual(self.zones.pressed(10, 10, 0), "stick")
        self.zones.moving(30, 10, 0)
        self.assertTrue(self.hold.is_held(KEYS["right"]))
        self.assertFalse(self.hold.is_held(KEYS["left"]))
        self.assertFalse(self.hold.is_held(KEYS["up"]))
        self.assertFalse(self.hold.is_held(KEYS["down"]))

    def test_a_touch_inside_the_deadzone_does_not_move(self):
        # The centre is the touch point, not the zone's middle: a thumb at the
        # far corner that hardly moves stays still instead of walking down.
        deadzone = self.zones.deadzone
        self.zones.pressed(150, 190, 0)
        self.zones.moving(150 + deadzone, 190 - deadzone, 0)
        self.assertEqual(self.hold.held(), {})

    def test_a_small_drag_turns(self):
        # Big enough to be deliberate, small enough that a thumb does not have
        # to swipe: one pixel past the deadzone already turns.
        self.zones.pressed(80, 100, 0)
        self.zones.moving(80 + self.zones.deadzone + 1, 100, 0)
        self.assertTrue(self.hold.is_held(KEYS["right"]))

    def test_both_directions_of_one_finger_can_be_down(self):
        self.zones.pressed(80, 100, 0)
        self.zones.moving(60, 60, 0)
        self.assertTrue(self.hold.is_held(KEYS["left"]))
        self.assertTrue(self.hold.is_held(KEYS["up"]))

    def test_a_second_finger_cannot_steal_the_joystick(self):
        self.zones.pressed(80, 100, 0)
        self.assertIsNone(self.zones.pressed(100, 80, 1))
        self.zones.moving(40, 100, 1)
        self.assertEqual(self.hold.held(), {})

    def test_a_second_finger_in_the_same_band_is_ignored(self):
        # Two fingers in the fire band would otherwise share one key: the
        # first one to lift would release it while the other still presses.
        self.assertEqual(self.zones.pressed(240, 180, 0), "fire")
        self.assertIsNone(self.zones.pressed(250, 190, 1))

        self.assertIsNone(self.zones.released(250, 190, 1))
        self.assertTrue(self.hold.is_held(KEYS["fire"]))

        self.assertEqual(self.zones.released(240, 180, 0), "fire")
        self.assertFalse(self.hold.is_held(KEYS["fire"]))

    def test_two_fingers_in_the_menu_band_open_it_once(self):
        self.zones.pressed(240, 20, 0)
        self.zones.pressed(250, 30, 1)
        self.assertEqual(self.keys, [
            (KEYS["menu"], True), (KEYS["menu"], False)])

    def test_the_fire_band_keeps_working_after_the_other_finger_lifts(self):
        self.zones.pressed(240, 180, 0)
        self.zones.pressed(80, 100, 1)
        self.zones.moving(40, 100, 1)
        self.zones.released(40, 100, 1)
        self.assertTrue(self.hold.is_held(KEYS["fire"]))

    def test_a_reordered_panel_still_walks_and_fires(self):
        # The whole path the watch takes: a panel that reports the newest
        # finger first must still leave the left thumb on the stick.
        panel = FakePanel([(0, 80, 100)])
        fingers = TouchFingers(panel)

        def apply(events):
            for finger, phase, x, y in events:
                if phase == TouchFingers.PRESSED:
                    self.zones.pressed(x, y, finger)
                elif phase == TouchFingers.MOVING:
                    self.zones.moving(x, y, finger)
                else:
                    self.zones.released(x, y, finger)

        apply(fingers.poll())
        panel.touches = [(0, 240, 180), (1, 60, 100)]
        apply(fingers.poll())
        apply(fingers.poll())
        self.assertTrue(self.hold.is_held(KEYS["left"]))
        self.assertTrue(self.hold.is_held(KEYS["fire"]))

    def test_reset_lets_go_of_every_zone(self):
        self.zones.pressed(80, 100, 0)
        self.zones.moving(40, 100, 0)
        self.zones.pressed(240, 180, 1)
        self.zones.reset()
        self.assertEqual(self.hold.held(), {})
        self.assertIsNone(self.zones.zone(0))
        self.assertIsNone(self.zones.zone(1))

    # -- a swipe the frame loop only saw twice ----------------------------

    def test_a_quick_swipe_still_turns(self):
        # PRESSED then RELEASED with no MOVING in between: the release point is
        # the only evidence of where the thumb went.
        self.zones.pressed(80, 100, 0)
        self.assertEqual(self.keys, [])
        self.assertEqual(self.zones.released(40, 100, 0), "stick")
        self.assertEqual(self.keys, [(KEYS["left"], True)])
        self.assertTrue(self.hold.is_held(KEYS["left"]))
        # tap_held keeps it down for one engine tic and then lets go.
        self.hold.tick(time.ticks_add(time.ticks_ms(), 1000))
        self.assertEqual(self.keys[-1], (KEYS["left"], False))

    def test_a_quick_vertical_swipe_turns_up_or_down(self):
        self.zones.pressed(80, 100, 0)
        self.zones.released(80, 40, 0)
        self.assertEqual(self.keys, [(KEYS["up"], True)])

        self.keys = []
        self.zones.pressed(80, 100, 0)
        self.zones.released(80, 160, 0)
        self.assertEqual(self.keys, [(KEYS["down"], True)])

    def test_a_quick_diagonal_swipe_moves_one_axis_only(self):
        # A menu gesture that moves two rows at once because the thumb went
        # diagonally is worse than one that picks the axis it travelled most.
        self.zones.pressed(80, 100, 0)
        self.zones.released(40, 70, 0)
        self.assertEqual(self.keys, [(KEYS["left"], True)])
        self.assertFalse(self.hold.is_held(KEYS["up"]))

    def test_a_quick_swipe_inside_the_deadzone_does_nothing(self):
        self.zones.pressed(80, 100, 0)
        self.zones.released(80 + self.zones.deadzone, 100, 0)
        self.assertEqual(self.keys, [])
        self.assertEqual(self.hold.held(), {})

    def test_a_dragged_stick_does_not_get_a_second_step_on_release(self):
        self.zones.pressed(80, 100, 0)
        self.zones.moving(40, 100, 0)
        self.assertEqual(self.keys, [(KEYS["left"], True)])
        self.zones.released(40, 100, 0)
        # The held key is released, and the release does not tap again.
        self.assertEqual(self.keys, [
            (KEYS["left"], True), (KEYS["left"], False)])
        self.assertEqual(self.hold.held(), {})


class MenuSwipeTest(unittest.TestCase):
    """Finger travel in, menu rows out: no timer, no inertia."""

    def setUp(self):
        self.swipe = MenuSwipe(step=16)

    def _move(self, *ys):
        steps = 0
        for y in ys:
            steps += self.swipe.moving(0, y)
        return steps

    def test_the_default_step_is_two_drawn_rows(self):
        # The MaTouch playtest: 16 px per row crossed the list twice as fast
        # as the finger expected under load, so the default is 32 logical px.
        self.assertEqual(MENU_SWIPE_STEP, 32)
        swipe = MenuSwipe()
        swipe.pressed(0, 100)
        self.assertEqual(swipe.moving(0, 69), 0)
        self.assertEqual(swipe.moving(0, 68), -1)

    def test_a_short_swipe_crosses_one_row(self):
        self.swipe.pressed(0, 100)
        self.assertEqual(self._move(90), 0)
        self.assertEqual(self._move(84), -1)

    def test_the_step_count_follows_the_travel_not_the_sample_count(self):
        # The same 80 px, sampled as two jumps or as eight small moves.
        self.swipe.pressed(0, 100)
        self.assertEqual(self._move(60, 20), -5)

        self.swipe.pressed(0, 100)
        self.assertEqual(self._move(90, 80, 70, 60, 50, 40, 30, 20), -5)

    def test_one_long_swipe_can_traverse_the_whole_list(self):
        self.swipe.pressed(0, 200)
        self.assertEqual(self._move(0), -12)
        self.assertEqual(self.swipe.released(0, 0)[0], 0)

    def test_holding_still_generates_nothing(self):
        self.swipe.pressed(0, 100)
        self.assertEqual(self._move(100, 100, 100), 0)

    def test_reversing_moves_back_without_lifting(self):
        self.swipe.pressed(0, 100)
        self.assertEqual(self._move(84), -1)
        self.assertEqual(self._move(100), 1)
        self.assertEqual(self._move(116), 1)

    def test_a_reversal_does_not_spend_the_new_travel_cancelling_old(self):
        # 100 -> 95 is below one row. Without the rebaseline, the next 20 px
        # down would have to cancel those 5 px first and would not step.
        self.swipe.pressed(0, 100)
        self.assertEqual(self._move(95), 0)
        self.assertEqual(self._move(115), 1)

    def test_the_release_position_counts(self):
        self.swipe.pressed(0, 100)
        self.assertEqual(self.swipe.released(0, 84), (-1, True))
        # The finger is forgotten: a later move cannot keep scrolling.
        self.assertEqual(self.swipe.moving(0, 0), 0)

    def test_a_tap_never_reports_a_scroll(self):
        self.swipe.pressed(0, 100)
        self.assertEqual(self.swipe.released(0, 105), (0, False))

    def test_a_swipe_is_flagged_so_a_tap_is_not_also_activated(self):
        self.swipe.pressed(0, 100)
        self.assertEqual(self._move(80), -1)
        self.assertTrue(self.swipe.scrolled(0))
        self.assertEqual(self.swipe.released(0, 80), (0, True))
