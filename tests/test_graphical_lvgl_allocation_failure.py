"""
Graphical test: LVGL carries on when it cannot get memory.

The PNG below declares 4096x4096 pixels, so decoding it needs 64 MB, more than
the desktop or a board has. LVGL's allocator used to raise MemoryError from
inside LVGL's C code. The error skipped LVGL's own cleanup: the display stayed
"rendering", so the next widget change hung, and an error inside
lv.task_handler() left the timer handler marked as running, so nothing was
drawn again. LVGL now gets NULL, like from any C allocator, and skips the image.

Where LVGL itself asserts that an allocation worked (a label's text, a
widget), MemoryError is still raised, as before, instead of LVGL halting.
"""

import gc
import time
import unittest

import lvgl as lv

import mpos.ui
from mpos.ui.testing import wait_for_render

_PNG_4096X4096 = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x10\x00\x00\x00\x10\x00\x08\x06\x00\x00\x00\xf2\xa3$\x17"
    b"\x00\x00\x00\x08IDATx\x9c\x03\x00\x00\x00\x00\x01H\x06\x89\xd2"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


class TestGraphicalLvglAllocationFailure(unittest.TestCase):

    def setUp(self):
        self.broken = False
        self.task_handler = getattr(mpos.ui, "task_handler", None)
        if self.task_handler:
            self.task_handler.disable()
            time.sleep_ms(1)
        self.screen = lv.obj()
        lv.screen_load(self.screen)
        self.label = lv.label(self.screen)
        self.label.set_text("")
        self.image = lv.image(self.screen)
        self.dsc = lv.image_dsc_t({
            "header": {
                "magic": lv.IMAGE_HEADER_MAGIC,
                "cf": lv.COLOR_FORMAT.RAW_ALPHA,
                "w": 4096,
                "h": 4096,
            },
            "data_size": len(_PNG_4096X4096),
            "data": _PNG_4096X4096,
        })
        wait_for_render(2)

    def tearDown(self):
        if self.broken:
            return
        try:
            lv.screen_load(lv.obj())
            self.screen.delete()
        finally:
            if self.task_handler:
                self.task_handler.enable()

    def draw(self):
        try:
            lv.refr_now(None)
        except MemoryError as e:
            self.broken = True
            self.fail("MemoryError escaped from LVGL's C code: %s" % e)

    def test_an_image_too_large_to_decode_is_skipped(self):
        self.image.set_src(self.dsc)
        self.draw()

    def test_a_text_too_large_to_copy_raises_memory_error(self):
        gc.collect()
        try:
            text = "x" * (gc.mem_free() * 6 // 10)
        except MemoryError:
            self.skipTest("the heap has no block for the test text")
        with self.assertRaises(MemoryError):
            self.label.set_text(text)
        text = None
        gc.collect()
        self.label.set_text("ok")
        self.draw()
        self.assertEqual(self.label.get_text(), "ok")

    def test_lvgl_keeps_running_after_a_failed_decode(self):
        self.image.set_src(self.dsc)
        self.draw()
        fired = []
        timer = lv.timer_create(lambda t: fired.append(1), 0, None)
        timer.set_repeat_count(1)
        wait_for_render(2)
        self.assertEqual(fired, [1])
        self.image.delete()
        self.label.set_text("still drawing")
        self.draw()
