"""
Graphical test: an app can drop a decoded image from LVGL's caches.

LVGL keeps every decoded image in its image cache, and every image header in
its header cache, keyed by the image source, until newer images need the room.
lv.image.cache_drop(src) drops both for one source, or for every source when
src is None, so an app that decodes a large picture once can free it at once.
"""

import binascii
import gc
import os
import time
import unittest

import lvgl as lv

import mpos.ui

_LARGE_PNG = binascii.a2b_base64(
    b"iVBORw0KGgoAAAANSUhEUgAAAUAAAAFACAYAAADNkKWqAAADQ0lEQVR42u3UMQEAAAQAQVFE"
    b"E1UzenDDFfjhI6sH4KMQATBAAAMEMEAAAwQwQAADBDBAAAMEMEAAAwQwQAADBDBAAAMEMEAA"
    b"AwQwQAADBDBAAAMEMEAAAwQwQAADBDBAAAMEMEAAAwQMUAjAAAEMEMAAAQwQwAABDBDAAAEM"
    b"EMAAAQwQwAABDBDAAAEMEMAAAQwQwAABDBDAAAEMEMAAAQwQwAABDBDAAAEMEMAAAQwQMEAA"
    b"AwQwQAADBDBAAAMEMEAAAwQwQAADBDBAAAMEMEAAAwQwQAADBDBAAAMEMEAAAwQwQAADBDBA"
    b"AAMEMEAAAwQwQAADBAxQBMAAAQwQwAABDBDAAAEMEMAAAQwQwAABDBDAAAEMEMAAAQwQwAAB"
    b"DBDAAAEMEMAAAQwQwAABDBDAAAEMEMAAAQwQwAABDBAwQCEAAwQwQAADBDBAAAMEMEAAAwQw"
    b"QAADBDBAAAMEMEAAAwQwQAADBDBAAAMEMEAAAwQwQAADBDBAAAMEMEAAAwQwQAADBDBAwAAB"
    b"DBDAAAEMEMAAAQwQwAABDBDAAAEMEMAAAQwQwAABDBDAAAEMEMAAAQwQwAABDBDAAAEMEMAA"
    b"AQwQwAABDBDAAAEMEDBAEQADBDBAAAMEMEAAAwQwQAADBDBAAAMEMEAAAwQwQAADBDBAAAME"
    b"MEAAAwQwQAADBDBAAAMEMEAAAwQwQAADBDBAAAMEMEDAAIUADBDAAAEMEMAAAQwQwAABDBDA"
    b"AAEMEMAAAQwQwAABDBDAAAEMEMAAAQwQwAABDBDAAAEMEMAAAQwQwAABDBDAAAEMEMAAAQME"
    b"MEAAAwQwQAADBDBAAAMEMEAAAwQwQAADBDBAAAMEMEAAAwQwQAADBDBAAAMEMEAAAwQwQAAD"
    b"BDBAAAMEMEAAAwQwQMAARQAMEMAAAQwQwAABDBDAAAEMEMAAAQwQwAABDBDAAAEMEMAAAQwQ"
    b"wAABDBDAAAEMEMAAAQwQwAABDBDAAAEMEMAAAQwQwAABAxQCMEAAAwQwQAADBDBAAAMEMEAA"
    b"AwQwQAADBDBAAAMEMEAAAwQwQAADBDBAAAMEMEAAAwQwQAADBDBAAAMEMEAAAwQwQAADBAwQ"
    b"wAABDBDgugVFjaSfVQI3/gAAAABJRU5ErkJggg=="
)

_SMALL_PNG = binascii.a2b_base64(
    b"iVBORw0KGgoAAAANSUhEUgAAAKAAAACgCAYAAACLz2ctAAABOUlEQVR42u3SMQ0AAAjAMKQg"
    b"Dak4gwsNPD1qYFl05cCXEAEDYkAwIAYEA2JAMCAGBANiQDAgBgQDYkAwIAYEA2JAMCAGBANi"
    b"QDAgBgQDYkAwIAYEA2JAMCAGxIBCYEAMCAbEgGBADAgGxIBgQAwIBsSAYEAMCAbEgGBADAgG"
    b"xIBgQAwIBsSAYEAMCAbEgGBADAgGxIAYEAyIAcGAGBAMiAHBgBgQDIgBwYAYEAyIAcGAGBAM"
    b"iAHBgBgQDIgBwYAYEAyIAcGAGBAMiAExoAgYEAOCATEgGBADggExIBgQA4IBMSAYEAOCATEg"
    b"GBADggExIBgQA4IBMSAYEAOCATEgGBADggExIAYEA2JAMCAGBANiQDAgBgQDYkAwIAYEA2JA"
    b"MCAGBANiQDAgBgQDYkAwIAYEA2JAMCAGhLPAuqkhFdzWUgAAAABJRU5ErkJggg=="
)

_PATH = "data/_test_image_cache.png"
_SRC = "M:" + _PATH
_LARGE_DECODED = 320 * 320 * 4


class TestGraphicalLvglImageCache(unittest.TestCase):

    def setUp(self):
        self.task_handler = getattr(mpos.ui, "task_handler", None)
        if self.task_handler:
            self.task_handler.disable()
            time.sleep_ms(1)
        try:
            try:
                os.mkdir("data")
            except OSError:
                pass
            self.write(_LARGE_PNG)
            self.screen = lv.obj()
            lv.screen_load(self.screen)
            if hasattr(lv.image, "cache_drop"):
                lv.image.cache_drop(None)
            lv.refr_now(None)
        except Exception:
            if self.task_handler:
                self.task_handler.enable()
            raise

    def tearDown(self):
        try:
            if hasattr(lv.image, "cache_drop"):
                lv.image.cache_drop(_SRC)
            lv.screen_load(lv.obj())
            self.screen.delete()
            os.remove(_PATH)
        finally:
            if self.task_handler:
                self.task_handler.enable()

    def write(self, data):
        with open(_PATH, "wb") as f:
            f.write(data)

    def need_room(self):
        gc.collect()
        if gc.mem_free() < 4 * _LARGE_DECODED:
            self.skipTest("needs %d bytes free to decode the test image" % (4 * _LARGE_DECODED))

    def show(self):
        self.need_room()
        image = lv.image(self.screen)
        image.set_src(_SRC)
        lv.refr_now(None)
        return image

    def decode_and_delete(self):
        self.show().delete()
        lv.refr_now(None)

    def used(self):
        gc.collect()
        return gc.mem_alloc()

    def test_a_decoded_image_stays_cached_until_it_is_dropped(self):
        self.need_room()
        before = self.used()
        self.decode_and_delete()
        held = self.used() - before
        self.assertTrue(held > _LARGE_DECODED * 3 // 4, "cached: %d bytes" % held)
        same_path_in_another_string = "M:" + _PATH
        lv.image.cache_drop(same_path_in_another_string)
        held = self.used() - before
        self.assertTrue(held < _LARGE_DECODED // 4, "after the drop: %d bytes" % held)

    def test_none_drops_every_cached_image(self):
        self.need_room()
        before = self.used()
        self.decode_and_delete()
        lv.image.cache_drop(None)
        held = self.used() - before
        self.assertTrue(held < _LARGE_DECODED // 4, "after the drop: %d bytes" % held)

    def change_file_and_drop(self, drop):
        image = self.show()
        self.assertEqual(image.get_src_width(), 320)
        self.write(_SMALL_PNG)
        image.set_src(_SRC)
        self.assertEqual(image.get_src_width(), 320)
        drop(_SRC)
        image.set_src(_SRC)
        self.assertEqual(image.get_src_width(), 160)
        image.delete()

    def test_a_changed_file_shows_its_new_size_after_a_header_drop(self):
        self.change_file_and_drop(lv.image.header_cache_drop)

    def test_an_image_drop_also_drops_its_header(self):
        self.change_file_and_drop(lv.image.cache_drop)

    def test_the_cache_controls_are_bound(self):
        self.assertTrue(lv.image.cache_is_enabled())
        self.assertTrue(lv.image.header_cache_is_enabled())
        self.assertTrue(callable(lv.image.cache_resize))
        self.assertTrue(callable(lv.image.header_cache_resize))
