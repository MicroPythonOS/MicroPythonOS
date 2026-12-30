import logging

logger = logging.getLogger(__name__)

import lvgl as lv
import time

from ..time import epoch_seconds
from .camera_settings import CameraSettingsActivity
from ..camera_manager import CameraManager
from ..device_info import DeviceInfo
from .. import ui as mpos_ui
from ..app.activity import Activity

class CameraActivity(Activity):

    keep_screen_on = True
    CONFIGFILE = "config.json"
    SCANQR_CONFIG = "config_scanqr_mode.json"

    STATUS_NO_CAMERA = "No camera found."
    STATUS_SEARCHING_QR = "Searching QR codes...\n\nHold still and try varying scan distance (10-25cm) and make the QR code big (4-12cm). Ensure proper lighting."
    STATUS_FOUND_QR = "Found QR, trying to decode... hold still..."

    cam = None
    current_cam_buffer = None # Holds the current memoryview to prevent garba
    width = None
    height = None
    colormode = False

    image_dsc = None
    scanqr_mode = False
    scanqr_intent = False
    capture_timer = None

    CAPTURE_PERIOD_MS = 100
    MAX_CAPTURE_PERIOD_MS = 1000
    _capture_period = CAPTURE_PERIOD_MS
    _first_frame = True

    SAVE_CHUNK = 4096
    _save_timer = None
    _save_file = None
    _save_data = None
    _save_from_camera = False
    _save_pos = 0
    _save_name = None

    prefs = None # regular prefs
    scanqr_prefs = None # qr code scanning prefs
    
    # Widgets:
    main_screen = None
    image = None
    qr_label = None
    qr_button = None
    snap_button = None
    status_label = None
    status_label_cont = None
    open_link_button = None
    open_link_label = None

    def onCreate(self):
        self.main_screen = lv.obj()
        self.main_screen.set_style_pad_all(1, lv.PART.MAIN)
        self.main_screen.set_style_border_width(0, lv.PART.MAIN)
        self.main_screen.set_size(lv.pct(100), lv.pct(100))
        self.main_screen.remove_flag(lv.obj.FLAG.SCROLLABLE)

        # Initialize LVGL image widget
        self.image = lv.image(self.main_screen)
        self.image.align(lv.ALIGN.TOP_LEFT, 0, 0)
        self.close_button = lv.button(self.main_screen)
        close_label = lv.label(self.close_button)
        close_label.set_text(lv.SYMBOL.CLOSE)
        close_label.set_style_text_font(lv.font_montserrat_20, lv.PART.MAIN)
        close_label.center()
        self.close_button.add_event_cb(lambda e: self.finish(),lv.EVENT.CLICKED,None)
        # Settings button
        self.settings_button = lv.button(self.main_screen)
        settings_label = lv.label(self.settings_button)
        settings_label.set_text(lv.SYMBOL.SETTINGS)
        settings_label.set_style_text_font(lv.font_montserrat_20, lv.PART.MAIN)
        settings_label.center()
        self.settings_button.add_event_cb(lambda e: self.open_settings(),lv.EVENT.CLICKED,None)
        #self.zoom_button = lv.button(self.main_screen)
        #self.zoom_button.set_size(self.button_width, self.button_height)
        #self.zoom_button.align(lv.ALIGN.RIGHT_MID, 0, self.button_height + 5)
        #self.zoom_button.add_event_cb(self.zoom_button_click,lv.EVENT.CLICKED,None)
        #zoom_label = lv.label(self.zoom_button)
        #zoom_label.set_text("Z")
        #zoom_label.center()
        self.qr_button = lv.button(self.main_screen)
        self.qr_button.add_flag(lv.obj.FLAG.HIDDEN)
        self.qr_button.add_event_cb(self.qr_button_click,lv.EVENT.CLICKED,None)
        self.qr_label = lv.label(self.qr_button)
        self.qr_label.set_text(mpos_ui.QR_SYMBOL) # QR code symbol
        self.qr_label.set_style_text_font(lv.font_montserrat_24, lv.PART.MAIN)
        self.qr_label.center()

        self.snap_button = lv.button(self.main_screen)
        self.snap_button.add_flag(lv.obj.FLAG.HIDDEN)
        self.snap_button.add_event_cb(self.snap_button_click,lv.EVENT.CLICKED,None)
        snap_label = lv.label(self.snap_button)
        snap_label.set_text(lv.SYMBOL.OK)
        snap_label.center()
        self._add_focusable_buttons()

        self.status_label_cont = lv.obj(self.main_screen)
        self.status_label_cont.set_style_bg_color(lv.color_white(), lv.PART.MAIN)
        self.status_label_cont.set_style_bg_opa(66, lv.PART.MAIN)
        self.status_label_cont.set_style_border_width(0, lv.PART.MAIN)
        self.status_label = lv.label(self.status_label_cont)
        self.status_label.set_text(self.STATUS_NO_CAMERA)
        self.status_label.set_long_mode(lv.label.LONG_MODE.WRAP)
        self.status_label.set_width(lv.pct(100))
        self.status_label.center()

        # Action chip shown when a decoded QR is an app link the OS can open
        # (official store link or a registered urlPattern handler).
        self._last_qr_text = None
        self.open_link_button = lv.button(self.status_label_cont)
        self.open_link_button.align(lv.ALIGN.BOTTOM_MID, 0, 0)
        self.open_link_button.add_flag(lv.obj.FLAG.HIDDEN)
        self.open_link_button.add_event_cb(self._open_link_click, lv.EVENT.CLICKED, None)
        self.open_link_label = lv.label(self.open_link_button)
        self.open_link_label.set_text("")
        self.open_link_label.center()

        if mpos_ui.DisplayMetrics.width() < mpos_ui.DisplayMetrics.height():
            # poster
            self.button_width = int((mpos_ui.DisplayMetrics.width() / 4 ) - 5)
            self.button_height = 50
            self.resize_buttons()
            self.snap_button.set_size(self.button_height, self.button_height)
            self.close_button.align(lv.ALIGN.BOTTOM_RIGHT, 0, -5)
            self.settings_button.align_to(self.close_button, lv.ALIGN.OUT_LEFT_MID, -5, 0)
            self.qr_button.align(lv.ALIGN.BOTTOM_LEFT, 0, -5)
            self.snap_button.align_to(self.qr_button, lv.ALIGN.OUT_RIGHT_MID, 5, 0) # needs -2 to avoid being too low
            width = mpos_ui.DisplayMetrics.pct_of_width(85)
            height = mpos_ui.DisplayMetrics.pct_of_height(45)
            center_w = round((mpos_ui.DisplayMetrics.width() - width)/2)
            center_h = round((mpos_ui.DisplayMetrics.height() - self.button_height - 10 - height)/2)
        else:
            # landscape
            self.button_width = 75
            self.button_height = int((mpos_ui.DisplayMetrics.height() / 4 ) - 10)
            self.resize_buttons()
            self.snap_button.set_size(self.button_height, self.button_height)
            self.close_button.align(lv.ALIGN.TOP_RIGHT, 0, 0)
            self.settings_button.align_to(self.close_button, lv.ALIGN.OUT_BOTTOM_MID, 0, 10)
            self.qr_button.align(lv.ALIGN.BOTTOM_RIGHT, 0, 0)
            self.snap_button.align_to(self.qr_button, lv.ALIGN.OUT_TOP_MID, 0, -10)
            width = mpos_ui.DisplayMetrics.pct_of_width(70)
            height = mpos_ui.DisplayMetrics.pct_of_height(60)
            center_w = round((mpos_ui.DisplayMetrics.width() - self.button_width - 5 - width)/2)
            center_h = round((mpos_ui.DisplayMetrics.height() - height)/2)

        self.status_label_cont.set_pos(center_w,center_h)
        self.status_label_cont.set_size(width,height)
        self.setContentView(self.main_screen)
    
    def onResume(self, screen):
        self.scanqr_intent = self.getIntent().extras.get("scanqr_intent")
        self.status_label_cont.add_flag(lv.obj.FLAG.HIDDEN)
        if self.scanqr_mode or self.scanqr_intent:
            self.start_qr_decoding()
            if not self.cam and self.scanqr_mode:
                self.status_label.set_text(self.STATUS_NO_CAMERA)
                # leave it open so the user can read the error and maybe open the settings
        else:
            self.load_settings_cached()
            self.start_cam()
            self.qr_button.remove_flag(lv.obj.FLAG.HIDDEN)
            self.snap_button.remove_flag(lv.obj.FLAG.HIDDEN)

    def onPause(self, screen):
        if __debug__: logger.debug("camera app backgrounded, cleaning up...")
        try:
            self.stop_cam()
        finally:
            self._release_qr_decoder()
        if __debug__: logger.debug("camera app cleanup done.")

    def resize_buttons(self):
        self.close_button.set_size(self.button_width, self.button_height)
        self.settings_button.set_size(self.button_width, self.button_height)
        self.qr_button.set_size(self.button_width, self.button_height)
        self.snap_button.set_style_radius(self.button_width, lv.PART.MAIN)

    def _add_focusable_buttons(self):
        # K10 has only A and B, so give camera controls visible focus and a stable start.
        if DeviceInfo.get_hardware_id() != "unihiker_k10":
            return
        for button in (
            self.close_button,
            self.settings_button,
            self.qr_button,
            self.snap_button,
        ):
            mpos_ui.add_focus_highlight(button, width=2)
        lv.group_focus_obj(self.close_button)

# Merge common, mode-specific, and board-specific camera defaults.
    def _get_camera_defaults(self, mode_defaults, preview=True):
        defaults = {}
        defaults.update(CameraSettingsActivity.COMMON_DEFAULTS)
        defaults.update(mode_defaults)
        cameras = CameraManager.get_cameras()
        if cameras:
            defaults["vflip"] = cameras[0].get_default_vflip()
            resolution = cameras[0].get_default_resolution()
            if preview and resolution:
                defaults["resolution_width"], defaults["resolution_height"] = resolution
        return defaults

    def start_cam(self):
        # Init camera:
        cameras = CameraManager.get_cameras()
        if not cameras:
            self.cam = None
            self.status_label.set_text(self.STATUS_NO_CAMERA)
            self.status_label_cont.remove_flag(lv.obj.FLAG.HIDDEN)
            return False
        firstcam = cameras[0]
        self.cam = firstcam.init(self.width, self.height, self.colormode)
        if self.cam:
            self.image.set_rotation(-10 * firstcam.get_rotation_degrees()) # counter the rotation so * -1 and convert to tens-of-a-degree for LVGL
            # Apply saved camera settings, for internal camera for now:
            firstcam.apply_settings(self.cam, self.scanqr_prefs if self.scanqr_mode else self.prefs) # needs to be done AFTER the camera is initialized
            # Start refreshing:
            if __debug__: logger.debug("Camera app initialized, continuing...")
            self.update_preview_image()
            self._capture_period = self.CAPTURE_PERIOD_MS
            self._first_frame = True
            self.capture_timer = lv.timer_create(self.try_capture, self._capture_period, None)
            return True
        return False

    def stop_cam(self):
        if self._save_timer and self._save_from_camera:
            self._end_save("Picture not saved: the camera stopped", keep_file=False)
        if self.capture_timer:
            self.capture_timer.delete()
            self.capture_timer = None
        if self.cam:
            CameraManager.get_cameras()[0].deinit(self.cam)
        self.cam = None
        self.current_cam_buffer = None
        if self.image_dsc: # it's important to delete the image when stopping the camera, otherwise LVGL might try to display it and crash
            if __debug__: logger.debug("emptying self.current_cam_buffer...")
            self.image_dsc.data = None

    def load_settings_cached(self):
        from mpos import SharedPreferences
        if self.scanqr_mode:
            if __debug__: logger.debug("loading scanqr settings...")
            if not self.scanqr_prefs:
                scanqr_defaults = self._get_camera_defaults(CameraSettingsActivity.SCANQR_DEFAULTS, preview=False)
                self.scanqr_prefs = SharedPreferences(
                    self.appFullName,
                    filename=self.SCANQR_CONFIG,
                    defaults=scanqr_defaults
                )
            # Defaults come from constructor, no need to pass them here
            self.width = self.scanqr_prefs.get_int("resolution_width")
            self.height = self.scanqr_prefs.get_int("resolution_height")
            self.colormode = self.scanqr_prefs.get_bool("colormode")
        else:
            if not self.prefs:
                normal_defaults = self._get_camera_defaults(CameraSettingsActivity.NORMAL_DEFAULTS)
                self.prefs = SharedPreferences(self.appFullName, defaults=normal_defaults)
            # Defaults come from constructor, no need to pass them here
            self.width = self.prefs.get_int("resolution_width")
            self.height = self.prefs.get_int("resolution_height")
            self.colormode = self.prefs.get_bool("colormode")

    def update_preview_image(self):
        color_format = lv.COLOR_FORMAT.L8
        if self.colormode:
            firstcam = CameraManager.get_cameras()[0]
            if firstcam.get_rgb565_byte_swap():
                color_format = lv.COLOR_FORMAT.RGB565_SWAPPED
            else:
                color_format = lv.COLOR_FORMAT.RGB565
        self.image_dsc = lv.image_dsc_t({
            "header": {
                "magic": lv.IMAGE_HEADER_MAGIC,
                "w": self.width,
                "h": self.height,
                "stride": self.width * (2 if self.colormode else 1),
                "cf": color_format
            },
            'data_size': self.width * self.height * (2 if self.colormode else 1),
            'data': None # Will be updated per frame
        })
        self.image.set_src(self.image_dsc)
        if mpos_ui.DisplayMetrics.width() < mpos_ui.DisplayMetrics.height():
            target_h = mpos_ui.DisplayMetrics.width()
        else:
            target_h = mpos_ui.DisplayMetrics.height()
        target_w = target_h # square
        if __debug__: logger.debug("scaling to size: %sx%s" % (target_w, target_h))
        scale_factor_w = round(target_w * 256 / self.width)
        scale_factor_h = round(target_h * 256 / self.height)
        if __debug__: logger.debug("scale_factors: %s,%s" % (scale_factor_w, scale_factor_h))
        self.image.set_size(target_w, target_h)
        #self.image.set_scale(max(scale_factor_w,scale_factor_h)) # fills the entire screen but cuts off borders
        self.image.set_scale(min(scale_factor_w,scale_factor_h))

    def qrdecode_one(self):
        try:
            result = None
            before = time.ticks_ms()
            import qrdecode
            if self.colormode:
                # raises the same ValueError and TypeError as qrdecode(), caught below
                result = qrdecode.qrdecode_rgb565(self.current_cam_buffer, self.width, self.height)
            else:
                result = qrdecode.qrdecode(self.current_cam_buffer, self.width, self.height)
            after = time.ticks_ms()
            if __debug__: logger.debug("qrdecode took %sms" % (after-before))
        except ValueError as e:
            if __debug__: logger.debug("QR ValueError: %s", e)
            self.status_label.set_text(self.STATUS_SEARCHING_QR)
        except TypeError as e:
            if __debug__: logger.debug("QR TypeError: %s", e)
            self.status_label.set_text(self.STATUS_FOUND_QR)
        except Exception as e:
            if __debug__: logger.debug("QR got other error: %s", e)
        #result = bytearray("INSERT_TEST_QR_DATA_HERE", "utf-8")
        if result is None:
            return
        result = self.remove_bom(result)
        result = self.print_qr_buffer(result)
        if __debug__: logger.debug("QR decoding found: %s" % (result))
        if self.scanqr_intent:
            self.stop_qr_decoding(activate_non_qr_mode=False)
            self.setResult(True, result)
            self.finish()
        else:
            self.status_label.set_text(result) # in the future, the status_label text should be copy-paste-able
            self._maybe_offer_open_link(result)
            self.stop_qr_decoding()

    def snap_button_click(self, e):
        if __debug__: logger.debug("Taking picture...")
        # Would be nice to check that there's enough free space here, and show an error if not...
        import os
        path = "data/images"
        try:
            os.mkdir("data")
        except OSError:
            pass
        try:
            os.mkdir(path)
        except OSError:
            pass
        if self.current_cam_buffer is None or len(self.current_cam_buffer) == 0:
            if __debug__: logger.debug("snap_button_click: won't save empty image")
            return
        if self._save_timer:
            self._show_status("Still saving the previous picture...")
            return
        data = None
        try:
            data = CameraManager.get_cameras()[0].encode_jpeg(self.current_cam_buffer, self.width, self.height, self.colormode)
        except Exception as e:
            logger.error("JPEG encoding failed: %s", e)
        from_camera = not data
        if data:
            filename = f"{path}/picture_{epoch_seconds()}_{self.width}x{self.height}.jpg"
        else:
            colorname = "RGB565" if self.colormode else "GRAY"
            filename = f"{path}/picture_{epoch_seconds()}_{self.width}x{self.height}_{colorname}.raw"
            data = self.current_cam_buffer
        # Check enough free space?
        stat = os.statvfs(path)
        free_space = stat[0] * stat[3]
        size_needed = len(data)
        if __debug__: logger.debug("Free space %s and size needed %s" % (free_space, size_needed))
        if free_space < size_needed:
            self._show_status(f"Free storage space is {free_space}, need {size_needed}, not saving...")
            return
        try:
            self._save_file = open(filename, "wb")
        except OSError as e:
            logger.error("Error writing to file: %s" % (e))
            return
        self._save_data = memoryview(data)
        self._save_from_camera = from_camera
        self._save_pos = 0
        self._save_name = filename
        self._show_status("Saving picture...")
        self._save_timer = lv.timer_create(self._save_step, 10, None)

    def _save_step(self, timer):
        total = len(self._save_data)
        end = min(self._save_pos + self.SAVE_CHUNK, total)
        try:
            self._save_file.write(self._save_data[self._save_pos:end])
            if end == total:
                self._save_file.close()
                self._save_file = None
        except OSError as e:
            logger.error("Error writing to file: %s" % (e))
            self._end_save(f"Error writing {self._save_name}: {e}", keep_file=False)
            return
        self._save_pos = end
        if end < total:
            self._show_status("Saving picture... %d%%" % (end * 100 // total))
            return
        report = f"Successfully wrote image to {self._save_name}"
        if __debug__: logger.debug(report)
        self._end_save(report)

    def _end_save(self, report, keep_file=True):
        if self._save_file:
            try:
                self._save_file.close()
            except OSError as e:
                logger.error("Error closing file: %s" % (e))
        if not keep_file:
            import os
            try:
                os.remove(self._save_name)
            except OSError as e:
                logger.error("Error removing file: %s" % (e))
        self._save_timer.delete()
        self._save_timer = None
        self._save_file = None
        self._save_data = None
        self._save_from_camera = False
        self._show_status(report)

    def _show_status(self, text):
        try:
            self.status_label.set_text(text)
            self.status_label_cont.remove_flag(lv.obj.FLAG.HIDDEN)
        except Exception as e:
            if __debug__: logger.debug("status %s not shown: %s", text, e)
    
    def _maybe_offer_open_link(self, text):
        """Show the action chip when a decoded QR is an openable app link."""
        from mpos.content import deeplink
        label = deeplink.open_action_label(text)
        if label:
            self._last_qr_text = text
            self.open_link_label.set_text(label)
            self.open_link_button.remove_flag(lv.obj.FLAG.HIDDEN)
        else:
            self._last_qr_text = None
            self.open_link_button.add_flag(lv.obj.FLAG.HIDDEN)

    def _open_link_click(self, event):
        from mpos.content import deeplink
        if self._last_qr_text:
            deeplink.open_url(self._last_qr_text)

    def start_qr_decoding(self):
        if __debug__: logger.debug("Activating live QR decoding...")
        self.scanqr_mode = True
        if self.open_link_button:
            self.open_link_button.add_flag(lv.obj.FLAG.HIDDEN)
        self._last_qr_text = None
        oldwidth = self.width
        oldheight = self.height
        oldcolormode = self.colormode
        # Activate QR mode settings
        self.load_settings_cached()
        # Check if it's necessary to restart the camera:
        if not self.cam or self.width != oldwidth or self.height != oldheight or self.colormode != oldcolormode:
            if self.cam:
                self.stop_cam()
            self.start_cam()
        self.qr_label.set_text(lv.SYMBOL.EYE_CLOSE)
        self.status_label_cont.remove_flag(lv.obj.FLAG.HIDDEN)
        self.status_label.set_text(self.STATUS_SEARCHING_QR)
    
    def stop_qr_decoding(self, activate_non_qr_mode=True):
        if __debug__: logger.debug("Deactivating live QR decoding...")
        self.scanqr_mode = False
        self._release_qr_decoder()
        self.qr_label.set_text(mpos_ui.QR_SYMBOL)
        status_label_text = self.status_label.get_text()
        if status_label_text in (self.STATUS_NO_CAMERA, self.STATUS_SEARCHING_QR, self.STATUS_FOUND_QR): # if it found a QR code, leave it
            self.status_label_cont.add_flag(lv.obj.FLAG.HIDDEN)
        # Check if it's necessary to restart the camera:
        if not activate_non_qr_mode:
            return
        # Instead of checking if any setting changed, just reload and restart the camera:
        self.load_settings_cached()
        self.stop_cam()
        self.start_cam()
    
    def _release_qr_decoder(self):
        try:
            import qrdecode
            qrdecode.release()
        except Exception as e:
            logger.warning("Could not release the QR decoder: %s", e)

    def qr_button_click(self, e):
        if not self.scanqr_mode:
            self.start_qr_decoding()
        else:
            self.stop_qr_decoding()

    def open_settings(self):
        from ..content.intent import Intent
        intent = Intent(activity_class=CameraSettingsActivity, extras={"prefs": self.prefs if not self.scanqr_mode else self.scanqr_prefs, "scanqr_mode": self.scanqr_mode})
        self.startActivity(intent)

    @classmethod
    def capture_period_for(cls, busy_ms):
        return max(cls.CAPTURE_PERIOD_MS, min(cls.MAX_CAPTURE_PERIOD_MS, 2 * busy_ms))

    def _adapt_capture_period(self, busy_ms):
        period = self.capture_period_for(busy_ms)
        if self.capture_timer and abs(period - self._capture_period) >= 20:
            self._capture_period = period
            self.capture_timer.set_period(period)

    def try_capture(self, event):
        if not self.cam:
            return
        if self._save_timer and self._save_from_camera:
            return
        start = time.ticks_ms()
        try:
            buffer = CameraManager.get_cameras()[0].capture(self.cam, self.colormode)
        except Exception as e:
            logger.error("Camera capture exception: %s" % (e))
            self._adapt_capture_period(self.MAX_CAPTURE_PERIOD_MS)
            return
        if buffer is None:
            return
        self.current_cam_buffer = buffer
        # Display the image:
        self.image_dsc.data = self.current_cam_buffer
        #self.image.invalidate() # does not work so do this:
        self.image.set_src(self.image_dsc)
        lv.refr_now(None)
        busy_ms = time.ticks_diff(time.ticks_ms(), start)
        if self.scanqr_mode:
            try:
                # qrdecode_one() handles the decoder's exceptions; this keeps the
                # capture timer running if anything else in it raises
                self.qrdecode_one()
            except Exception as e:
                logger.error("self.qrdecode_one() raised: %s", e)
        try:
            self.cam.free_buffer()  # After QR decoding, free the old buffer, otherwise the camera doesn't provide a new one
        except Exception as e:
            pass # some camera API's don't have this
        if self._first_frame:
            self._first_frame = False
        else:
            self._adapt_capture_period(busy_ms)

    def print_qr_buffer(self, buffer):
        try:
            # Try to decode buffer as a UTF-8 string
            result = buffer.decode('utf-8')
            # Check if the string is printable (no control characters)
            if all(ord(c) >= 32 and not 127 <= ord(c) < 160 for c in result):
                return result
        except Exception as e:
            pass
        # If not a valid string or not printable, convert to hex
        hex_str = ' '.join([f'{b:02x}' for b in buffer])
        return hex_str.lower()
    
    # Byte-Order-Mark is added sometimes
    def remove_bom(self, buffer):
        bom = b'\xEF\xBB\xBF'
        if buffer.startswith(bom):
            return buffer[3:]
        return buffer
