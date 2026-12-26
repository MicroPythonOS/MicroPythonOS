"""
Graphical test: a closing activity stays visible while the previous screen
slides in over it.

finish_current_activity() stops the activity and empties its screen before the
500 ms slide starts, and an activity may release what its widgets show when it
is paused (the camera drops its frame). The screen that slides away therefore
showed only its background. It now shows a picture of the activity, taken
before the activity was paused.
"""

import gc
import unittest

import lvgl as lv

import mpos.ui
from mpos import Activity
from mpos.ui import view
from mpos.ui.testing import wait_for_render

_SLIDE_FRAMES = 40


class _Painted(Activity):

    def onCreate(self):
        self.screen = lv.obj()
        self.block = lv.obj(self.screen)
        self.block.set_size(lv.pct(100), lv.pct(100))
        self.block.set_style_bg_color(lv.color_hex(0xFF0000), lv.PART.MAIN)
        self.block.set_style_bg_opa(lv.OPA.COVER, lv.PART.MAIN)
        self.block.set_style_border_width(0, lv.PART.MAIN)
        self.block.set_style_radius(0, lv.PART.MAIN)
        self.block.center()
        self.setContentView(self.screen)

    def onPause(self, screen):
        self.block.add_flag(lv.obj.FLAG.HIDDEN)


def _no_picture(screen):
    return None


def _out_of_memory(screen):
    raise MemoryError("no room for the picture")


class TestGraphicalSlideOutKeepsContent(unittest.TestCase):

    def setUp(self):
        self.back_to_the_launcher()
        self.real_snapshot = view._snapshot_for_slide

    def tearDown(self):
        view._snapshot_for_slide = self.real_snapshot
        self.back_to_the_launcher()

    def back_to_the_launcher(self):
        for _ in range(10):
            if len(mpos.ui.screen_stack) <= 1:
                break
            mpos.ui.back_screen()
            wait_for_render(_SLIDE_FRAMES)

    def open(self):
        activity = _Painted()
        activity.screen_transition_ms = 240
        activity.onCreate()
        wait_for_render(_SLIDE_FRAMES)
        return activity

    def is_red(self, screen):
        width = screen.get_width()
        height = screen.get_height()
        size = width * height * 2
        buf = bytearray(size)
        dsc = lv.image_dsc_t()
        lv.snapshot_take_to_buf(screen, lv.COLOR_FORMAT.RGB565, dsc, buf, size)
        offset = ((height // 2) * width + width // 2) * 2
        pixel = buf[offset] | (buf[offset + 1] << 8)
        red = pixel >> 11
        green = (pixel >> 5) & 0x3F
        blue = pixel & 0x1F
        return red >= 28 and green <= 4 and blue <= 3

    def finish_and_check_the_slide(self):
        activity = self.open()
        stack_below = len(mpos.ui.screen_stack) - 1
        self.assertTrue(self.is_red(activity.screen))
        view.finish_current_activity()
        wait_for_render(1)
        shown = self.is_red(activity.screen)
        wait_for_render(_SLIDE_FRAMES)
        self.assertEqual(len(mpos.ui.screen_stack), stack_below)
        self.assertTrue(lv.screen_active() == mpos.ui.screen_stack[-1][1])
        self.assertEqual(len(view._slide_pictures), 0)
        return shown

    def test_the_closing_screen_keeps_its_picture_during_the_slide(self):
        self.assertTrue(self.finish_and_check_the_slide(), "the closing screen went blank before the slide ended")

    def test_the_picture_is_released_after_the_slide(self):
        screen = lv.screen_active()
        picture = screen.get_width() * screen.get_height() * 2
        self.finish_and_check_the_slide()
        gc.collect()
        before = gc.mem_alloc()
        for _ in range(3):
            self.finish_and_check_the_slide()
        gc.collect()
        grown = gc.mem_alloc() - before
        self.assertTrue(grown < picture, "%d bytes kept after three slides" % grown)

    def test_two_quick_backs_release_both_pictures(self):
        stack_below = len(mpos.ui.screen_stack)
        self.open()
        self.open()
        view.finish_current_activity()
        wait_for_render(3)
        view.finish_current_activity()
        wait_for_render(_SLIDE_FRAMES)
        self.assertEqual(len(mpos.ui.screen_stack), stack_below)
        self.assertTrue(lv.screen_active() == mpos.ui.screen_stack[-1][1])
        self.assertEqual(len(view._slide_pictures), 0)

    def test_without_a_picture_the_screen_closes_as_before(self):
        view._snapshot_for_slide = _no_picture
        self.assertFalse(self.finish_and_check_the_slide())

    def test_running_out_of_memory_for_the_picture_still_closes_the_screen(self):
        view._snapshot_for_slide = _out_of_memory
        self.assertFalse(self.finish_and_check_the_slide())
