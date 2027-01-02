# Uncomment this line if you want to be dropped to a REPL shell without loading any MicroPythonOS code:
# raise RuntimeError("/lib/mpos/main.py: dropping to REPL shell without loading any MicroPythonOS code")

import micropython

# Hosts connecting over serial mid-boot (e.g. mpremote entering raw REPL) send Ctrl-C,
# which would abort the boot scripts and leave the OS half-started at the REPL shell.
# Disable the interrupt character until the REPL is up; aiorepl manages it afterwards,
# and the ends of this file restore it on the fall-back-to-REPL paths.
if hasattr(micropython, "kbd_intr"):
    micropython.kbd_intr(-1)

import lvgl as lv
import os
import logging

import mpos
import mpos.ui
import mpos.ui.topmenu

from mpos import AppearanceManager, AppManager, BuildInfo, DeviceInfo, DisplayManager, DisplayMetrics, PowerManager, SharedPreferences, TaskManager

logger = logging.getLogger(__name__)

if __debug__:
    # Weird, this is always set, even when doing a normal "production" build?
    logger.warning("__debug__ is set so code compiled with opt_level 0")
else:
    logger.warning("__debug__ is not set so code compiled with opt_level > 0")


def _get_boot_splash_src():
    custom_splash = "M:data/images/boot_splash.png"
    try:
        os.stat("data/images/boot_splash.png")
        return custom_splash
    except Exception:
        return "M:builtin/res/MicroPythonOS-logo-white-long-w296.png"

def init_rootscreen(show_splash=True):
    """Initialize the root screen and set display metrics."""
    screen = lv.screen_active()
    disp = screen.get_display()
    width = disp.get_horizontal_resolution()
    height = disp.get_vertical_resolution()
    dpi = disp.get_dpi()

    # Initialize DisplayMetrics with actual display values
    DisplayMetrics.set_resolution(width, height)
    DisplayMetrics.set_dpi(dpi)
    if __debug__: logger.debug("init_rootscreen set resolution to %sx%s at %s DPI", width, height, dpi)
    if not show_splash:
        return

    # Show logo
    img = lv.image(screen)
    img.set_src(_get_boot_splash_src())
    if width < 296:
        img.set_scale(int(256 * width/296))
    img.set_blend_mode(lv.BLEND_MODE.DIFFERENCE)
    img.center()

def i2c_address_answers(i2c_bus, address):
    if __debug__: logger.debug("Attempting to write a single byte to I2C bus address 0x%02x...", address)
    try:
        # Attempt to write a single byte to the address
        # This will raise an exception if no device responds
        i2c_bus.writeto(address, b"")
        if __debug__: logger.debug("Write test successful")
        return True
    except OSError as e:
        if __debug__: logger.debug("No device at this address: %s", e)
        return False
    except Exception as e:
        # Handle any other exceptions gracefully
        if __debug__: logger.debug("scan error: %s", e)
        return False

def single_address_i2c_scan(i2c_bus, address):
    """
    Scan a specific I2C address to check if a device is present.

    Args:
        i2c_bus: An I2C bus object (machine.I2C instance)
        address: Integer address to scan (0-127)

    Returns:
        True if a device responds at the specified address, False otherwise
    """
    if not i2c_address_answers(i2c_bus, address):
        return False
    # On another board these pins can be a camera's data lines. They can look like
    # an answer now and then while they move, or from every address. A real device
    # answers again, and the reserved address 0x7F stays silent. That one gets
    # three tries, because a chip that was reset halfway through a read holds the
    # line low until it has seen a few clocks.
    for _ in range(3):
        if not i2c_address_answers(i2c_bus, 0x7F):
            return i2c_address_answers(i2c_bus, address)
    if __debug__: logger.debug("Every address answers, so this is not a device")
    return False

def detect_d_shell():
    from machine import Pin, SoftI2C

    def matches(scl, sda, addresses, register, expected, addrsize=8):
        try:
            bus = SoftI2C(
                scl=Pin(scl, Pin.IN, Pin.PULL_UP),
                sda=Pin(sda, Pin.IN, Pin.PULL_UP),
                freq=100000,
                timeout=10000,
            )
            for address in addresses:
                try:
                    value = bus.readfrom_mem(address, register, len(expected), addrsize=addrsize)
                    if value == expected:
                        return True
                except OSError:
                    continue
            return False
        finally:
            Pin(scl, Pin.IN, pull=None)
            Pin(sda, Pin.IN, pull=None)

    try:
        if not matches(41, 42, (0x5D, 0x14), 0x8140, b"911\x00", 16):
            return False
        return matches(7, 6, (0x6A, 0x6B), 0, b"\x05")
    except (OSError, ValueError):
        return False


def detect_lilygo_t_deck():
    # GPIO10 powers every T-Deck peripheral; the keyboard (ESP32-C3 at 0x55)
    # and the GT911 touch share I2C on sda=18/scl=8 and only answer once it is high.
    from machine import Pin, SoftI2C
    import time

    power = Pin(10, Pin.OUT, value=1)
    try:
        time.sleep_ms(300)
        bus = SoftI2C(
            scl=Pin(8, Pin.IN, Pin.PULL_UP),
            sda=Pin(18, Pin.IN, Pin.PULL_UP),
            freq=100000,
            timeout=10000,
        )
        # The GT911 answers quickly; the keyboard's ESP32-C3 may still be
        # booting, so only a board that has the touch waits for it.
        for _ in range(5):
            found = set(bus.scan())
            # The GT911 has one of these addresses. If both answer, all do: a line
            # is held low, such as the Waveshare 3.5"'s camera line on GPIO18.
            if (0x5D in found) == (0x14 in found):
                break
            if 0x55 in found:
                # A camera line that changes during the scan can look like both
                # chips. It cannot give the GT911's product id.
                try:
                    if bus.readfrom_mem(0x5D if 0x5D in found else 0x14, 0x8140, 4, addrsize=16) == b"911\x00":
                        return True
                except OSError as e:
                    if __debug__: logger.debug("No GT911 product id: %s", e)
            time.sleep_ms(200)
    except (OSError, ValueError) as e:
        if __debug__: logger.debug("lilygo_t_deck detection failed: %s", e)
    finally:
        Pin(8, Pin.IN, pull=None)
        Pin(18, Pin.IN, pull=None)
    power.init(Pin.IN, pull=None)
    return False


def detect_lilygo_t_hmi():
    from machine import Pin, SoftSPI
    import time

    try:
        sck = Pin(1)
        mosi = Pin(3)
        miso = Pin(4)
        cs = Pin(2, Pin.OUT, value=1)
        irq = Pin(9, Pin.IN, Pin.PULL_UP)

        spi = SoftSPI(
            baudrate=500000,
            polarity=0,
            phase=0,
            sck=sck,
            mosi=mosi,
            miso=miso,
        )

        def read_cmd(cmd):
            tx = bytearray([cmd, 0x00, 0x00])
            rx = bytearray(3)

            cs(0)
            spi.write_readinto(tx, rx)
            cs(1)

            return ((rx[1] << 8) | rx[2]) >> 3

        samples = []
        for _ in range(5):
            vals = (
                read_cmd(0xD0),  # X
                read_cmd(0x90),  # Y
                read_cmd(0xB0),  # Z1
                irq.value(),
            )
            samples.append(vals)
            if __debug__: logger.debug("T-HMI touch sample: %s", vals)
            time.sleep_ms(20)

        # Observed stable idle signature on LilyGO T-HMI:
        # X=0, Y=4095, Z1=0/1, IRQ=1
        signature_hits = sum(
            x == 0 and y == 4095 and z in (0, 1) and irqv == 1
            for x, y, z, irqv in samples
        )

        if __debug__: logger.debug("T-HMI signature hits: %s/5", signature_hits)

        if signature_hits >= 4:
            if __debug__: logger.debug("LilyGO T-HMI touch signature matched")
            return True

    except Exception as e:
        if __debug__: logger.debug("LilyGO T-HMI detection failed: %s", e)

    finally:
        try:
            Pin(1, Pin.IN, pull=None)
            Pin(2, Pin.IN, pull=None)
            Pin(3, Pin.IN, pull=None)
            Pin(4, Pin.IN, pull=None)
            Pin(9, Pin.IN, pull=None)
        except Exception:
            pass

    return False

def fail_save_i2c(sda, scl):
    from machine import I2C, Pin

    if __debug__: logger.debug("Try to I2C initialized on sda=%s scl=%s", sda, scl)
    try:
        i2c0 = I2C(0, sda=Pin(sda), scl=Pin(scl))
    except Exception as e:
        if __debug__: logger.debug("fail_save_i2c failed: %s", e)
        return None
    else:
        if __debug__: logger.debug("fail_save_i2c ok")
        return i2c0

def restore_i2c(sda, scl):
    from machine import Pin

    Pin(sda, Pin.IN, pull=None)
    Pin(scl, Pin.IN, pull=None)

def detect_board():
    import sys
    if sys.platform == "linux" or sys.platform == "darwin": # linux and macOS
        return "linux"
    elif sys.platform == "esp32":

        # First do unique_id-based board detections because they're
        # fast and don't mess with actual hardware configurations.
        # Not all prefixes are suitable for detection.
        import machine
        unique_id_prefixes = machine.unique_id()[0:3]

        if __debug__: logger.debug("unPhone ?")
        if unique_id_prefixes == b'\x30\x30\xf9':
            return "unphone"

        if __debug__: logger.debug("odroid_go ?")
        if unique_id_prefixes == b'\x30\xae\xa4':
            return "odroid_go"

        if __debug__: logger.debug("squixl ?")
        if unique_id_prefixes == b'\xb8\xf8\x62':  # Unexpected Maker SQUiXL (MAC b8:f8:62)
            return "squixl"

        # Do I2C-based board detection
        # IMPORTANT: ESP32 GPIO 6-11 are internal SPI flash pins and will cause WDT reset if used.
        # ESP32-S3 has more usable GPIOs (up to 48). Detect chip variant first to skip unsafe probes.
        machine_name = sys.implementation._machine.upper()
        is_esp32s3 = "S3" in machine_name
        is_esp32p4 = "P4" in machine_name

        if is_esp32p4:
            # ESP32-P4 boards get their own probes: the xtensa boards' pin
            # numbers below map to unrelated peripherals on the P4 (MIPI,
            # SDIO to the Wi-Fi co-processor, ...) and an I2C probe on them
            # hangs the chip hard, before the REPL is reachable.
            if __debug__: logger.debug("waveshare_esp32_p4_wifi6_touch_lcd_4_3 ?")
            if i2c0 := fail_save_i2c(sda=7, scl=8):
                if single_address_i2c_scan(i2c0, 0x5D) or single_address_i2c_scan(i2c0, 0x14):  # GT911 touch (either address)
                    return "waveshare_esp32_p4_wifi6_touch_lcd_4_3"
                restore_i2c(7, 8)
            if __debug__: logger.debug("Unknown ESP32-P4 board")
            return None

        if is_esp32s3:
            if detect_d_shell():
                return "d_shell"

            # Before the T-Watch probe (drives GPIO10/11) and the T-Display S3
            # fallback (GPIO0 and GPIO14 also read high on a T-Deck).
            if __debug__: logger.debug("lilygo_t_deck ?")
            if detect_lilygo_t_deck():
                return "lilygo_t_deck"

            if __debug__: logger.debug("lilygo_t_hmi ?")
            if detect_lilygo_t_hmi():
                return "lilygo_t_hmi"

            # Do I2C-based board detection
            if __debug__: logger.debug("lilygo_t_watch_s3_plus ?")
            if i2c0 := fail_save_i2c(sda=10, scl=11):
                if single_address_i2c_scan(i2c0, 0x19): # IMU on 0x19, vibrator on 0x5A and scan also shows: [52, 81]
                    return "lilygo_t_watch_s3_plus" # example MAC address: D0:CF:13:33:36:306
                restore_i2c(sda=10, scl=11)

            if __debug__: logger.debug("unihiker_k10 ?")
            if i2c0 := fail_save_i2c(sda=47, scl=48):
                if single_address_i2c_scan(i2c0, 0x20): # XL9535 GPIO expander present only on UniHiker K10
                    return "unihiker_k10"
                restore_i2c(sda=47, scl=48)

            if __debug__: logger.debug("matouch_esp32_s3_spi_ips_2_8_with_camera_ov3660 ?")
            if i2c0 := fail_save_i2c(sda=39, scl=38):
                if single_address_i2c_scan(i2c0, 0x14) or single_address_i2c_scan(i2c0, 0x5D): # "ghost" or real GT911 touch screen
                    return "matouch_esp32_s3_spi_ips_2_8_with_camera_ov3660"
                restore_i2c(sda=39, scl=38) # fix pin 39 (data0) breaking lilygo_t_display_s3's display

            if __debug__: logger.debug("waveshare_esp32_s3_touch_lcd_2 ?")
            if i2c0 := fail_save_i2c(sda=48, scl=47):
                # IO48 is floating on matouch_esp32_s3_spi_ips_2_8_with_camera_ov3660 and therefore, using that for I2C will find many devices, so do this after matouch_esp32_s3_spi_ips_2_8_with_camera_ov3660
                if single_address_i2c_scan(i2c0, 0x15) and single_address_i2c_scan(i2c0, 0x6B): # CST816S touch screen and IMU
                    return "waveshare_esp32_s3_touch_lcd_2"
                restore_i2c(sda=48, scl=47) # fix pin 47 (data6) and 48 (data7) breaking lilygo_t_display_s3's display

            if __debug__: logger.debug("waveshare_esp32_s3_touch_lcd_1_54 ?")
            if i2c0 := fail_save_i2c(sda=42, scl=41):
                # CST816S touch (0x15) + ES8311 audio codec (0x18) on this bus
                # is unique to the ESP32-S3-Touch-LCD-1.54: its sibling, the
                # ESP32-S3-Touch-LCD-2, has the CST816S on sda=48/scl=47
                # together with a QMI8658 IMU instead of the codec.
                if single_address_i2c_scan(i2c0, 0x15) and single_address_i2c_scan(i2c0, 0x18):
                    return "waveshare_esp32_s3_touch_lcd_1_54"
                # Some units come out of reset with the touch controller
                # unresponsive (held in reset by the LCD-2 probe above, which
                # drives GPIO47, the touch reset line): the ES8311 codec +
                # ES7210 mic ADC pair is still unique to this board.
                if single_address_i2c_scan(i2c0, 0x18) and single_address_i2c_scan(i2c0, 0x40):
                    return "waveshare_esp32_s3_touch_lcd_1_54"
                restore_i2c(sda=42, scl=41)

            if __debug__: logger.debug("freenove_esp32s3_display ?")
            if i2c0 := fail_save_i2c(sda=16, scl=15):
                if single_address_i2c_scan(i2c0, 0x38): # FT6336G touch controller
                    return "freenove_esp32s3_display"
                restore_i2c(sda=16, scl=15)

            if __debug__: logger.debug("fri3d_2024/2026 ?")
            if i2c0 := fail_save_i2c(sda=9, scl=18):
                if single_address_i2c_scan(i2c0, 0x6A): # ) 0x15: CST8 touch, 0x6A: IMU
                    return "fri3d_2026"
                if single_address_i2c_scan(i2c0, 0x6B): # IMU (plus possibly the Communicator's LANA TNY at 0x38)
                    return "fri3d_2024"
                restore_i2c(sda=9, scl=18)

            if __debug__: logger.debug("waveshare_esp32_s3_touch_lcd_3_5 ?")
            if i2c0 := fail_save_i2c(sda=8, scl=7):
                # PCA9554 IO expander (LCD reset/CS) + FT6336 touch: this pair on
                # this bus is unique to the ESP32-S3-Touch-LCD-3.5 (the freenove
                # board's FT6336G sits on sda=16/scl=15, the unihiker's expander
                # on sda=47/scl=48).
                if single_address_i2c_scan(i2c0, 0x20) and single_address_i2c_scan(i2c0, 0x38):
                    return "waveshare_esp32_s3_touch_lcd_3_5"
                restore_i2c(sda=8, scl=7)

            if __debug__: logger.debug("m5stack_cores3_se ?")
            if i2c0 := fail_save_i2c(sda=12, scl=11):
                # AXP2101 power management and AW9523B IO expander
                if single_address_i2c_scan(i2c0, 0x34) and single_address_i2c_scan(i2c0, 0x58):
                    return "m5stack_cores3_se"
                restore_i2c(sda=12, scl=11)

        else: # not is_esp32s3

            if __debug__: logger.debug("m5stack_core2/fire, t_watch_2020 ?")
            if i2c0 := fail_save_i2c(sda=21, scl=22):
                if single_address_i2c_scan(i2c0, 0x34): # AXP192 power management (Core2 has it, Fire doesn't)
                    return "m5stack_core2"
                if single_address_i2c_scan(i2c0, 0x35): # AXP202 power management
                    return "lilygo_t_watch_2020_v1"
                if single_address_i2c_scan(i2c0, 0x68): # IMU (MPU6886)
                    return "m5stack_fire"
                restore_i2c(sda=21, scl=22)

        # On devices without I2C, we use known GPIO states
        from machine import Pin

        if is_esp32s3:
            if __debug__: logger.debug("(emulated) lilygo_t_display_s3 ?")
            try:
                # 2 buttons have PCB pull-ups so they'll be high unless pressed
                pin0 = Pin(0, Pin.IN)
                pin14 = Pin(14, Pin.IN)
                if pin0.value() == 1 and pin14.value() == 1:
                    return "lilygo_t_display_s3" # display gets confused by the i2c stuff below
            except Exception as e:
                if __debug__: logger.debug("lilygo_t_display_s3 detection got exception: %s", e)
        else:
            if __debug__: logger.debug("(emulated) lilygo_t4 ?")
            try:
                pin37 = Pin(37, Pin.IN)
                pin38 = Pin(38, Pin.IN)
                pin39 = Pin(39, Pin.IN)
                if pin37.value() == 1 and pin38.value() == 1 and pin39.value() == 1:
                    return "lilygo_t4"
            except Exception as e:
                if __debug__: logger.debug("lilygo_t4 detection got exception: %s", e)

        if __debug__: logger.debug("Unknown board: couldn't detect known I2C devices or unique_id prefix")

# EXECUTION STARTS HERE
if __debug__: logger.debug("MicroPythonOS %s running lib/mpos/main.py", BuildInfo.version.release)

# Needed to load the logo and firmware files for boards from storage:
try:
    import freezefs_mount_builtin  # noqa E401
except Exception as e:
    # This will throw an exception if there is already a "/builtin" folder present
    logger.warning("could not import/run freezefs_mount_builtin: %s", e)

lv.init()

# Create a focusgroup if none exists yet
focusgroup = lv.group_get_default()
if not focusgroup:
    focusgroup = lv.group_create()
    focusgroup.set_default()

if DeviceInfo.hardware_id != "missing-hardware-info":
    logger.warning("DeviceInfo.hardware_id already set to '%s', skipping board detection", DeviceInfo.hardware_id)
    board = DeviceInfo.hardware_id
    try:
        __import__(f"mpos.board.{board}")
    except ImportError:
        logger.warning("No board file 'mpos.board.%s' found, continuing without it", board)
else:
    board = detect_board()
    if board:
        if __debug__: logger.warning("Detected %s system, importing mpos.board.%s", board, board)
        DeviceInfo.set_hardware_id(board)
        __import__(f"mpos.board.{board}")
    else:
        # It makes no sense to continue, because we have no display etc...
        raise RuntimeError("No board detected, exit initialization!")

if lv.display_get_default() is None:
    # A board file that registers no LVGL display (e.g. a board whose display
    # driver is still being brought up) must stop here: init_rootscreen() would
    # otherwise dereference a NULL display and panic the chip into a reboot
    # loop, with no REPL to debug from.
    raise RuntimeError("Board file mpos.board.%s registered no display, exit initialization!" % board)

DisplayManager.init()
PowerManager.init()

# Allow LVGL M:/path/to/file or M:relative/path/to/file to work for image set_src etc
import mpos.fs_driver
fs_drv = lv.fs_drv_t()
mpos.fs_driver.fs_register(fs_drv, 'M')

prefs = SharedPreferences("com.micropythonos.settings") # if not value is set, it will start the HowTo app

fast_wake_app = None
if PowerManager.woke_from_deep_sleep():
    fast_wake_app = PowerManager.get_fast_wake_app(prefs)
    if fast_wake_app is not None:
        logger.warning(
            "deep-sleep wake (%s): fast path to %s",
            PowerManager.get_wake_cause(),
            fast_wake_app,
        )

AppearanceManager.init(prefs)
init_rootscreen(show_splash=fast_wake_app is None) # shows the boot logo on a normal boot
mpos.ui.topmenu.create_notification_bar()
mpos.ui.topmenu.create_drawer()
mpos.ui.handle_back_swipe()
mpos.ui.handle_top_swipe()

# Clear top menu, notification bar, swipe back and swipe down buttons
# Ideally, these would be stored in a different focusgroup that is used when the user opens the drawer
focusgroup = lv.group_get_default()
focusgroup.remove_all_objs() #  might be better to save and restore the group for "back" actions

# Custom exception handler that does not deinit() the TaskHandler because then the UI hangs:
def custom_exception_handler(e):
    logger.error("TaskHandler's custom_exception_handler called: %s", e)
    import sys
    sys.print_exception(e)  # NOQA
    # No need to deinit() and re-init LVGL:
    #mpos.ui.task_handler.deinit() # default task handler does this, but then things hang
    #focusgroup = lv.group_get_default()
        # otherwise it does focus_next and then crashes while doing lv.deinit()
        #focusgroup.remove_all_objs()
        #focusgroup.delete()
    #lv.deinit()

# 5ms is recommended for MicroPython+LVGL on desktop (less results in lower framerate but still okay)
# 1ms gives highest framerate on esp32-s3's but might has side effects: RMT (used for IR RX) timing is off
def change_task_handler(period_ms=2):
    import mpos.ui
    if hasattr(mpos.ui, "task_handler"):
        mpos.ui.task_handler.disable() # this fixes the decode of the real remote!
        mpos.ui.task_handler.deinit()
    import task_handler
    mpos.ui.task_handler = task_handler.TaskHandler(duration=period_ms, exception_hook=custom_exception_handler)
    # Convenient for apps to be able to access these:
    mpos.ui.task_handler.TASK_HANDLER_STARTED = task_handler.TASK_HANDLER_STARTED
    mpos.ui.task_handler.TASK_HANDLER_FINISHED = task_handler.TASK_HANDLER_FINISHED
    from mpos.ui import render_guard
    render_guard.install(mpos.ui.task_handler, task_handler.TASK_HANDLER_STARTED)
    from mpos.audio import playback_turn
    playback_turn.install(mpos.ui.task_handler, task_handler.TASK_HANDLER_STARTED)

mpos.ui.change_task_handler = change_task_handler # make it accessible
mpos.ui.change_task_handler()

# Start launcher first so it's always at bottom of stack
started_launcher = False
import utime
_t0 = utime.ticks_ms()
launcher_app = AppManager.get_launcher()
logger.warning("refresh_apps took %d ms", utime.ticks_diff(utime.ticks_ms(), _t0))
if fast_wake_app is not None:
    if AppManager.get(fast_wake_app) is not None and AppManager.start_app(fast_wake_app) is True:
        started_launcher = True
        logger.warning(
            "fast wake startup took %d ms",
            utime.ticks_diff(utime.ticks_ms(), _t0),
        )
    else:
        fast_wake_app = None
if fast_wake_app is None:
    if launcher_app is None:
        logger.warning("No launcher app found")
    else:
        started_launcher = AppManager.start_app(launcher_app.fullname)
        # Then start auto_start_app_early if configured
        auto_start_app_early = prefs.get_string("auto_start_app_early", "com.micropythonos.howto")
        if auto_start_app_early and launcher_app.fullname != auto_start_app_early:
            result = AppManager.start_app(auto_start_app_early)
            if result is not True:
                logger.warning("could not run %s app", auto_start_app_early)
        else:
            auto_start_app = prefs.get_string("auto_start_app", None)
            if auto_start_app and launcher_app.fullname != auto_start_app and auto_start_app_early != auto_start_app:
                result = AppManager.start_app(auto_start_app)
                if result is not True:
                    logger.warning("could not run %s app", auto_start_app)

# Start boot services (apps declaring boot_completed in manifest)
try:
    import mpos.app.system_services  # noqa: F401
    AppManager.start_boot_services()
except Exception as e:
    logger.error("Couldn't start boot services: %s", e)

# USB host mode (--usb builds): CDC device mode is the default. The host
# stack starts only on explicit request: persisted flag (Settings "USB
# Host Mode"), unless BOOT is held (physical escape back to CDC).
try:
    from mpos.usb import USBManager
    if USBManager.host_boot_requested():
        USBManager.activate()
except Exception as e:
    logger.error("USB host boot arm failed: %s", e)

async def ota_rollback_cancel():
    try:
        from esp32 import Partition
        Partition.mark_app_valid_cancel_rollback()
    except Exception as e:
        logger.warning("could not mark this update as valid: %s", e)

if not started_launcher:
    logger.warning("launcher failed to start, not cancelling OTA update rollback")
else:
    TaskManager.create_task(ota_rollback_cancel()) # only gets started after TaskManager.start()

try:
    TaskManager.start() # do this at the end because it doesn't return
except KeyboardInterrupt as k:
    if __debug__: logger.debug("TaskManager.start() got KeyboardInterrupt, falling back to REPL shell...") # only works if no aiorepl is running
except Exception as e:
    logger.error("TaskManager.start() got exception: %s", e)

# Falling through to the REPL shell: restore the Ctrl-C interrupt character for it.
if hasattr(micropython, "kbd_intr"):
    micropython.kbd_intr(3)
