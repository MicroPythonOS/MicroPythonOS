"""
Graphical test: the Camera activity keeps the UI responsive while it shows
frames and saves pictures.

- A camera's capture() may return None when no newer frame is ready; the
  preview then keeps the frame it shows and does no work.
- The capture timer slows down when a capture plus redraw takes long, so the
  UI loop stays at least half idle and taps still get through. QR decoding
  and the first frame after a start do not count, and a camera error slows
  the timer down as far as it goes.
- A picture is saved a chunk at a time from an LVGL timer: as JPEG when the
  camera can encode one, otherwise straight from the camera's frame, with the
  preview paused so the frame stays as it is. A raw save ends when the camera
  stops (its frame is gone then); a JPEG save carries on.
"""

import os
import time
import unittest

import lvgl as lv

import mpos.ui
from mpos import CameraManager
from mpos.ui.camera_activity import CameraActivity

IMAGES_DIR = "data/images"


def _exists(path):
    try:
        os.stat(path)
        return True
    except OSError:
        return False


class _FakeTimer:
    def __init__(self):
        self.periods = []

    def set_period(self, period):
        self.periods.append(period)

    def delete(self):
        pass


class _FakeCamera:
    def __init__(self, frames, jpeg=None, error=None):
        self.frames = list(frames)
        self.jpeg = jpeg
        self.error = error
        self.captures = 0
        self.encoded = []

    def capture(self, cam, colormode):
        self.captures += 1
        if self.error:
            raise self.error
        return self.frames.pop(0) if self.frames else None

    def encode_jpeg(self, buffer, width, height, colormode):
        self.encoded.append((bytes(buffer), width, height, colormode))
        return self.jpeg


class _FailingFile:
    def write(self, data):
        raise OSError(28)

    def close(self):
        pass


class TestGraphicalCameraCapture(unittest.TestCase):

    def setUp(self):
        self.task_handler = getattr(mpos.ui, "task_handler", None)
        if self.task_handler:
            self.task_handler.disable()
            time.sleep_ms(1)
        self.cameras = CameraManager._cameras
        self.had_data_dir = _exists("data")
        self.had_images_dir = _exists(IMAGES_DIR)
        self.activity = CameraActivity()
        self.activity.main_screen = lv.obj()
        self.activity.image = lv.image(self.activity.main_screen)
        self.activity.status_label_cont = lv.obj(self.activity.main_screen)
        self.activity.status_label = lv.label(self.activity.status_label_cont)
        self.activity.width = 4
        self.activity.height = 2
        self.activity.colormode = True
        self.activity.cam = object()
        self.activity.capture_timer = _FakeTimer()
        self.activity._capture_period = CameraActivity.CAPTURE_PERIOD_MS
        self.activity._first_frame = False

    def tearDown(self):
        try:
            CameraManager._cameras = self.cameras
            timer = self.activity._save_timer
            if timer:
                timer.delete()
            saving = self.activity._save_file
            if saving:
                saving.close()
            name = self.activity._save_name
            if name and _exists(name):
                os.remove(name)
            if not self.had_images_dir and _exists(IMAGES_DIR) and not os.listdir(IMAGES_DIR):
                os.rmdir(IMAGES_DIR)
            if not self.had_data_dir and _exists("data") and not os.listdir("data"):
                os.rmdir("data")
            self.activity.main_screen.delete()
        finally:
            if self.task_handler:
                self.task_handler.enable()

    def use_camera(self, fake):
        camera = CameraManager.Camera(
            lens_facing=CameraManager.CameraCharacteristics.LENS_FACING_BACK,
            capture=fake.capture,
            encode_jpeg=fake.encode_jpeg,
        )
        CameraManager._cameras = [camera]
        self.activity.update_preview_image()
        return camera

    def finish_save(self):
        steps = 0
        while self.activity._save_timer and steps < 1000:
            self.activity._save_step(None)
            steps += 1
        self.assertIsNone(self.activity._save_timer)
        name = self.activity._save_name
        with open(name, "rb") as f:
            return name, f.read()

    def test_camera_keeps_the_screen_on(self):
        self.assertTrue(CameraActivity.keep_screen_on)

    def test_capture_period_keeps_the_loop_half_idle(self):
        self.assertEqual(CameraActivity.capture_period_for(10), CameraActivity.CAPTURE_PERIOD_MS)
        self.assertEqual(CameraActivity.capture_period_for(150), 300)
        self.assertEqual(CameraActivity.capture_period_for(5000), CameraActivity.MAX_CAPTURE_PERIOD_MS)

    def test_no_new_frame_keeps_the_current_one(self):
        frame = bytearray(16)
        self.use_camera(_FakeCamera([frame, None]))
        self.activity.try_capture(None)
        self.assertTrue(self.activity.current_cam_buffer is frame)
        self.activity.try_capture(None)
        self.assertTrue(self.activity.current_cam_buffer is frame)

    def test_slow_frames_slow_the_capture_timer(self):
        self.use_camera(_FakeCamera([bytearray(16)]))
        self.activity._adapt_capture_period(150)
        self.assertEqual(self.activity.capture_timer.periods, [300])
        self.activity._adapt_capture_period(10)
        self.assertEqual(self.activity.capture_timer.periods, [300, CameraActivity.CAPTURE_PERIOD_MS])

    def test_a_shown_frame_adapts_the_timer_except_the_first(self):
        self.use_camera(_FakeCamera([bytearray(16), bytearray(16), None]))
        measured = []
        self.activity._adapt_capture_period = measured.append
        self.activity._first_frame = True
        self.activity.try_capture(None)
        self.assertEqual(measured, [])
        self.activity.try_capture(None)
        self.assertEqual(len(measured), 1)
        self.assertTrue(0 <= measured[0] < 1000)
        self.activity.try_capture(None)
        self.assertEqual(len(measured), 1)

    def test_capture_error_slows_the_timer_right_down(self):
        self.use_camera(_FakeCamera([], error=OSError("no frame")))
        self.activity.try_capture(None)
        self.assertEqual(self.activity.capture_timer.periods, [CameraActivity.MAX_CAPTURE_PERIOD_MS])

    def test_snap_saves_the_frame_in_chunks_with_the_preview_paused(self):
        frame = bytearray(range(16))
        fake = _FakeCamera([frame, bytearray(16)])
        self.use_camera(fake)
        self.activity.SAVE_CHUNK = 5  # several chunks
        self.activity.try_capture(None)
        self.activity.snap_button_click(None)
        self.assertIsNotNone(self.activity._save_timer)
        self.activity._save_step(None)
        self.activity.try_capture(None)
        self.assertEqual(fake.captures, 1)
        self.assertTrue(self.activity.current_cam_buffer is frame)
        name, data = self.finish_save()
        self.assertTrue(name.endswith("_4x2_RGB565.raw"))
        self.assertEqual(data, bytes(range(16)))
        self.assertIn(name, self.activity.status_label.get_text())
        self.activity.try_capture(None)
        self.assertEqual(fake.captures, 2)

    def test_snap_saves_jpeg_when_the_camera_encodes(self):
        fake = _FakeCamera([bytearray(16)], jpeg=b"\xff\xd8jpeg\xff\xd9")
        self.use_camera(fake)
        self.activity.try_capture(None)
        self.activity.snap_button_click(None)
        name, data = self.finish_save()
        self.assertTrue(name.endswith("_4x2.jpg"))
        self.assertEqual(data, b"\xff\xd8jpeg\xff\xd9")
        self.assertEqual(fake.encoded, [(bytes(16), 4, 2, True)])

    def test_snap_falls_back_to_raw_when_encoding_fails(self):
        self.use_camera(_FakeCamera([bytearray(16)], jpeg=None))
        self.activity.try_capture(None)
        self.activity.snap_button_click(None)
        name, data = self.finish_save()
        self.assertTrue(name.endswith(".raw"))
        self.assertEqual(len(data), 16)

    def test_snap_refuses_an_empty_frame(self):
        self.use_camera(_FakeCamera([]))
        self.activity.current_cam_buffer = bytearray(0)
        self.activity.snap_button_click(None)
        self.assertIsNone(self.activity._save_timer)
        self.assertIsNone(self.activity._save_name)

    def test_stopping_the_camera_drops_a_raw_save(self):
        self.use_camera(_FakeCamera([bytearray(range(16))]))
        self.activity.SAVE_CHUNK = 5
        self.activity.try_capture(None)
        self.activity.snap_button_click(None)
        self.activity._save_step(None)
        name = self.activity._save_name
        self.assertTrue(_exists(name))
        self.activity.stop_cam()
        self.assertIsNone(self.activity._save_timer)
        self.assertIsNone(self.activity.current_cam_buffer)
        self.assertFalse(_exists(name))

    def test_stopping_the_camera_lets_a_jpeg_save_finish(self):
        self.use_camera(_FakeCamera([bytearray(16)], jpeg=b"\xff\xd8a longer jpeg\xff\xd9"))
        self.activity.SAVE_CHUNK = 5
        self.activity.try_capture(None)
        self.activity.snap_button_click(None)
        self.activity._save_step(None)
        self.activity.stop_cam()
        self.assertIsNotNone(self.activity._save_timer)
        name, data = self.finish_save()
        self.assertEqual(data, b"\xff\xd8a longer jpeg\xff\xd9")

    def test_write_error_removes_the_partial_file(self):
        self.use_camera(_FakeCamera([bytearray(range(16))]))
        self.activity.SAVE_CHUNK = 5
        self.activity.try_capture(None)
        self.activity.snap_button_click(None)
        self.activity._save_step(None)
        name = self.activity._save_name
        self.activity._save_file.close()
        self.activity._save_file = _FailingFile()
        self.activity._save_step(None)
        self.assertIsNone(self.activity._save_timer)
        self.assertFalse(_exists(name))
        self.assertIn("Error writing", self.activity.status_label.get_text())


class TestCameraJpegHook(unittest.TestCase):

    def test_camera_without_encoder_returns_none(self):
        cam = CameraManager.Camera(lens_facing=CameraManager.CameraCharacteristics.LENS_FACING_BACK)
        self.assertIsNone(cam.encode_jpeg(bytearray(8), 2, 2, True))

    def test_camera_encoder_is_called(self):
        cam = CameraManager.Camera(
            lens_facing=CameraManager.CameraCharacteristics.LENS_FACING_BACK,
            encode_jpeg=lambda buf, w, h, color: ("J%dx%d%s" % (w, h, "c" if color else "g")).encode(),
        )
        self.assertEqual(cam.encode_jpeg(bytearray(8), 2, 2, False), b"J2x2g")
