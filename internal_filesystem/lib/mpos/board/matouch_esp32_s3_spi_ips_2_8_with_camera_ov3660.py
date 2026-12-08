import logging

logger = logging.getLogger(__name__)

if __debug__: logger.debug("matouch_esp32_s3_spi_ips_2_8_with_camera_ov3660.py initialization")
# Hardware initialization for Makerfabs MaTouch ESP32-S3 SPI 2.8" with Camera
# Manufacturer's website: https://www.makerfabs.com/matouch-esp32-s3-spi-ips-2-8-with-camera-ov3660.html
# Hardware Specifications:
# - MCU: ESP32-S3 with 16MB Flash, 8MB Octal PSRAM
# - Display: 2.8" IPS LCD, 320x240 resolution, ST7789 driver, SPI interface
# - Touch: GT911 capacitive touch controller (5-point), I2C interface
# - Camera: OV3660 (3MP, up to 2048x1536)
# - No IMU sensor (unlike Fri3d and Waveshare boards)
# - No NeoPixel LEDs
# - No buzzer or I2S audio

from micropython import const
import drivers.display.st7789 as st7789
import lcd_bus
import machine

import lvgl as lv

import mpos.ui

# Pin configuration for Display (SPI)
# Correct pins from hardware schematic
SPI_BUS = 1
SPI_FREQ = 80000000
LCD_SCLK = 14
LCD_MOSI = 13
LCD_MISO = 12
LCD_DC = 21
LCD_CS = 15
LCD_BL = 48

I2C_FREQ = 400000

# Display resolution
TFT_HOR_RES = 320
TFT_VER_RES = 240

# Initialize SPI bus for display
spi_bus = machine.SPI.Bus(
    host=SPI_BUS,
    mosi=LCD_MOSI,
    miso=LCD_MISO,
    sck=LCD_SCLK
)

display_bus = lcd_bus.SPIBus(
    spi_bus=spi_bus,
    freq=SPI_FREQ,
    dc=LCD_DC,
    cs=LCD_CS,
)

# Allocate frame buffers
# Buffer size calculation: 2 bytes per pixel (RGB565) * width * height / divisor
# Using 28800 bytes (same as Waveshare and Fri3d) for good performance
_BUFFER_SIZE = const(28800)
fb1 = display_bus.allocate_framebuffer(_BUFFER_SIZE, lcd_bus.MEMORY_INTERNAL | lcd_bus.MEMORY_DMA)
fb2 = display_bus.allocate_framebuffer(_BUFFER_SIZE, lcd_bus.MEMORY_INTERNAL | lcd_bus.MEMORY_DMA)

# Initialize ST7789 display
mpos.ui.main_display = st7789.ST7789(
    data_bus=display_bus,
    frame_buffer1=fb1,
    frame_buffer2=fb2,
    display_width=TFT_VER_RES,
    display_height=TFT_HOR_RES,
    color_space=lv.COLOR_FORMAT.RGB565,
    color_byte_order=st7789.BYTE_ORDER_BGR,
    rgb565_byte_swap=True,
    backlight_pin=LCD_BL,
    backlight_on_state=st7789.STATE_PWM,
)

mpos.ui.main_display.init(st7789.PROFILE_LEGACY)
mpos.ui.main_display.set_power(True)
mpos.ui.main_display.set_backlight(100)

# Touch handling
# The camera leaves the GT911 unusable, so the touch indev is re-created after
# a capture. Keep the object: another indev (the BOOT button below) is
# registered too, and the camera repair must not grab whichever one is first.
_touch_indev = None


def init_touch():
    global _touch_indev
    try:
        import i2c
        i2c_bus = i2c.I2C.Bus(host=0, scl=38, sda=39, freq=I2C_FREQ, use_locks=False)
        import drivers.indev.gt911 as gt911
        touch_dev = i2c.I2C.Device(bus=i2c_bus, dev_id=gt911.I2C_ADDR, reg_bits=gt911.BITS)
        indev = gt911.GT911(touch_dev, reset_pin=1, interrupt_pin=40, debug=False) # debug makes it slower
        from mpos import InputManager
        # A repair (camera init/deinit) calls this again while the old indev is
        # still registered; replace it instead of adding a second touch device.
        if _touch_indev is not None:
            InputManager.unregister_indev(_touch_indev)
        _touch_indev = indev
        InputManager.register_indev(indev)
    except Exception as e:
        logger.error("Touch init got exception: %s" % (e))
init_touch()

# BOOT button (GPIO0) as a KEYPAD indev: ESC, the OS back key, which a game
# also takes as its one action button (see InputManager.button_keys). The pin
# also sits on the CH340 auto-reset line, so it is polled by the indev instead
# of interrupt-driven - a glitch from attaching a serial port is then less
# likely to register as a press. On the press edge it still closes the
# foreground screen, which is what this button has always done.
io0_pin = machine.Pin(0, machine.Pin.IN, machine.Pin.PULL_UP)
_io0_last = False


def io0_read_cb(indev, data):
    global _io0_last
    data.continue_reading = False
    pressed = io0_pin.value() == 0
    data.key = lv.KEY.ESC
    if pressed:
        data.state = lv.INDEV_STATE.PRESSED
        if not _io0_last:
            try:
                mpos.ui.back_screen()
            except Exception:
                pass
    else:
        data.state = lv.INDEV_STATE.RELEASED
    _io0_last = pressed

# Initialize LVGL
lv.init()

from mpos import InputManager

_io0_indev = lv.indev_create()
_io0_indev.set_type(lv.INDEV_TYPE.KEYPAD)
_io0_indev.set_read_cb(io0_read_cb)
_io0_indev.set_group(lv.group_get_default())
_io0_indev.set_display(lv.display_get_default())
_io0_indev.enable(True)
InputManager.register_indev(_io0_indev, button_keys=(lv.KEY.ESC,))

# Initialize SD card in SDIO mode
from mpos import SDCardManager
SDCardManager.init(cmd_pin=2, clk_pin=42, d0_pin=41)

# === LED HARDWARE ===
# Note: MaTouch ESP32-S3 has no NeoPixel LEDs
# LightsManager will not be initialized (functions will return False)

# === CAMERA HARDWARE ===
from mpos import CameraManager

def init_cam(width, height, colormode):
    global _touch_indev
    toreturn = None
    try:
        from camera import Camera, GrabMode, PixelFormat

        # Map resolution to FrameSize enum using CameraManager
        frame_size = CameraManager.resolution_to_framesize(width, height)
        if __debug__: logger.debug("init_internal_cam: Using FrameSize %s for %sx%s" % (frame_size, width, height))

        # Try to initialize, with one retry for I2C poweroff issue
        max_attempts = 3
        for attempt in range(max_attempts):
            try:
                cam = Camera(
                    data_pins=[7,5,4,6,16,8,3,46],
                    vsync_pin=11,
                    href_pin=10,
                    sda_pin=39,
                    scl_pin=38,
                    pclk_pin=17,
                    xclk_pin=9,
                    xclk_freq=20000000,
                    powerdown_pin=-1,
                    reset_pin=-1,
                    pixel_format=PixelFormat.RGB565 if colormode else PixelFormat.GRAYSCALE,
                    frame_size=frame_size,
                    #grab_mode=GrabMode.WHEN_EMPTY,
                    grab_mode=GrabMode.LATEST,
                    fb_count=1
                )
                cam.set_vflip(True)

                toreturn=cam
                break
            except Exception as e:
                if attempt < max_attempts-1:
                    logger.error("init_cam attempt %s failed: %s, retrying..." % (attempt, e))
                else:
                    logger.error("init_cam final exception: %s" % (e))
                    break

        if toreturn:
            # disable and enable touch pad because camera initialization breaks it
            try:
                from mpos import InputManager
                indev = _touch_indev
                if indev is not None:
                    InputManager.unregister_indev(indev)
                    _touch_indev = None
                if __debug__: logger.debug("input disabled")
            except Exception as e:
                logger.error("init_cam: disabling indev got exception: %s" % (e))
            init_touch()

    except Exception as e:
        logger.error("init_cam exception: %s" % (e))

    return toreturn

def deinit_cam(cam):
    cam.deinit()
    # Power off, otherwise it keeps using a lot of current
    try:
        from machine import Pin, I2C
        i2c = I2C(1, scl=Pin(38), sda=Pin(39))  # Adjust pins and frequency
        camera_addr = 0x3C # for OV3660
        reg_addr = 0x3008
        reg_high = (reg_addr >> 8) & 0xFF  # 0x30
        reg_low = reg_addr & 0xFF         # 0x08
        power_off_command = 0x42 # Power off command
        i2c.writeto(camera_addr, bytes([reg_high, reg_low, power_off_command]))
    except Exception as e:
        logger.error("Warning: powering off camera got exception: %s" % (e))
    import time
    time.sleep_ms(100)
    init_touch()

def capture_cam(cam_obj, colormode):
    return cam_obj.capture()

def apply_cam_settings(cam_obj, prefs):
    return CameraManager.ov_apply_camera_settings(cam_obj, prefs)

# MaTouch ESP32-S3 has OV3660 camera (3MP, up to 2048x1536)
# Camera pins are available but initialization is handled by the camera driver
CameraManager.add_camera(CameraManager.Camera(
    lens_facing=CameraManager.CameraCharacteristics.LENS_FACING_FRONT,
    name="OV3660",
    vendor="OmniVision",
    init=init_cam,
    deinit=deinit_cam,
    capture=capture_cam,
    apply_settings=apply_cam_settings
))

if __debug__: logger.debug("matouch_esp32_s3_spi_ips_2_8_with_camera_ov3660.py finished")
if __debug__: logger.debug("Board capabilities:")
if __debug__: logger.debug(" - Display: 320x240 ST7789 with GT911 touch")
if __debug__: logger.debug(" - Camera: OV3660 (3MP)")
if __debug__: logger.debug(" - No LEDs")
