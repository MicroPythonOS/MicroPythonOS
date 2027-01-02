# LilyGO T-Deck / T-Deck Plus: ESP32-S3 (16 MB flash, 8 MB octal PSRAM),
# 2.8" ST7789 320x240 IPS, GT911 touch, ESP32-C3 I2C keyboard, trackball,
# MAX98357A speaker, ES7210 microphone ADC, SX1262 LoRa, TF card and (Plus)
# a GPS module.
#
# Pinout: https://github.com/Xinyuan-LilyGO/T-Deck (examples/UnitTest/utilities.h)

import logging
import time

import machine
from machine import Pin
import lcd_bus
import lvgl as lv
import i2c

import drivers.display.st7789 as st7789
import drivers.indev.gt911 as gt911
import mpos.ui
from mpos import AudioManager, BatteryManager, InputManager

logger = logging.getLogger(__name__)

POWER_ON = 10  # enables power to every peripheral: must be high before anything else

SPI_SCK = 40
SPI_MOSI = 41
SPI_MISO = 38
TFT_CS = 12
TFT_DC = 11
TFT_BACKLIGHT = 42
SDCARD_CS = 39
RADIO_CS = 9
RADIO_BUSY = 13
RADIO_RST = 17
RADIO_DIO1 = 45

I2C_SDA = 18
I2C_SCL = 8
TOUCH_INT = 16
KEYBOARD_INT = 46
ES7210_ADDR = 0x40

TRACKBALL_UP = 3
TRACKBALL_DOWN = 15
TRACKBALL_LEFT = 1
TRACKBALL_RIGHT = 2
TRACKBALL_CLICK = 0

I2S_BCK = 7
I2S_WS = 5
I2S_DOUT = 6
MIC_MCLK = 48
MIC_LRCK = 21
MIC_SCK = 47
MIC_DIN = 14

BATTERY_ADC = 4
GPS_TX = 43
GPS_RX = 44

WIDTH = 240
HEIGHT = 320
# 45 landscape lines (28800 bytes). Both buffers are internal DMA RAM, which app
# threads' stacks also need: a quarter screen each (38400) left too little.
BUFFER_SIZE = HEIGHT * 45 * 2

# === POWER ===
power_on = Pin(POWER_ON, Pin.OUT, value=1)
# Every device on the shared SPI bus must be deselected before the bus is used.
tft_cs = Pin(TFT_CS, Pin.OUT, value=1)
sdcard_cs = Pin(SDCARD_CS, Pin.OUT, value=1)
radio_cs = Pin(RADIO_CS, Pin.OUT, value=1)
time.sleep_ms(500)  # the keyboard's ESP32-C3 needs time to boot after power-on

# === DISPLAY ===
try:
    spi_bus = machine.SPI.Bus(host=1, sck=SPI_SCK, mosi=SPI_MOSI, miso=SPI_MISO)
except Exception as error:
    logger.error("Error initializing T-Deck SPI bus: %s", error)
    time.sleep(3)
    machine.reset()

display_bus = lcd_bus.SPIBus(spi_bus=spi_bus, freq=80000000, dc=TFT_DC, cs=TFT_CS)
fb1 = display_bus.allocate_framebuffer(BUFFER_SIZE, lcd_bus.MEMORY_INTERNAL | lcd_bus.MEMORY_DMA)
fb2 = display_bus.allocate_framebuffer(BUFFER_SIZE, lcd_bus.MEMORY_INTERNAL | lcd_bus.MEMORY_DMA)
display = st7789.ST7789(
    data_bus=display_bus,
    display_width=WIDTH,
    display_height=HEIGHT,
    frame_buffer1=fb1,
    frame_buffer2=fb2,
    backlight_pin=TFT_BACKLIGHT,
    backlight_on_state=st7789.STATE_PWM,
    color_space=lv.COLOR_FORMAT.RGB565,
    color_byte_order=st7789.BYTE_ORDER_RGB,
    rgb565_byte_swap=True,
)
mpos.ui.main_display = display
display.init(st7789.PROFILE_GENERIC)
display.set_power(True)
display.set_backlight(100)

# === TOUCH + KEYBOARD (shared I2C bus) ===
i2c_bus = i2c.I2C.Bus(host=0, scl=I2C_SCL, sda=I2C_SDA, freq=400000, use_locks=False)

touch = None
for touch_address in (0x5D, 0x14):
    try:
        touch_device = i2c.I2C.Device(bus=i2c_bus, dev_id=touch_address, reg_bits=16)
        product_id = bytearray(4)
        touch_device.write_readinto(b"\x81\x40", product_id)
        if bytes(product_id) != b"911\x00":
            raise OSError("Unexpected GT911 identity %s" % bytes(product_id))
        # The GT911 reports in the panel's portrait frame, mirrored against
        # LVGL's 90-degree rotation: _180 mirrors both axes before LVGL turns it.
        # LVGL rotates the pointer point itself (lv_indev.c, indev_pointer_proc),
        # so startup_rotation is the inverse compensation, not the display rotation.
        touch = gt911.GT911(device=touch_device, startup_rotation=lv.DISPLAY_ROTATION._180, debug=False)
        InputManager.register_indev(touch)
        break
    except OSError as error:
        if __debug__: logger.debug("T-Deck GT911 not at 0x%02x: %s", touch_address, error)
if touch is None:
    logger.warning("T-Deck touch unavailable")

display.set_rotation(lv.DISPLAY_ROTATION._90)  # landscape, keyboard below the screen

from drivers.indev.lilygo_t_deck_keyboard import TDeckKeyboard

keyboard = TDeckKeyboard(
    i2c_bus,
    trackball_pins=(
        Pin(TRACKBALL_UP, Pin.IN, Pin.PULL_UP),
        Pin(TRACKBALL_DOWN, Pin.IN, Pin.PULL_UP),
        Pin(TRACKBALL_LEFT, Pin.IN, Pin.PULL_UP),
        Pin(TRACKBALL_RIGHT, Pin.IN, Pin.PULL_UP),
    ),
    click_pin=Pin(TRACKBALL_CLICK, Pin.IN, Pin.PULL_UP),
)
keyboard.set_group(lv.group_get_default())
InputManager.register_indev(keyboard, button_keys=(lv.KEY.ENTER, lv.KEY.ESC))

# === AUDIO ===
AudioManager.add(
    AudioManager.Output(
        name="Speaker",
        kind="i2s",
        i2s_pins={"sck": I2S_BCK, "ws": I2S_WS, "sd": I2S_DOUT},
    )
)

try:
    import drivers.codec.es7210 as es7210_drv

    class _CodecI2C:
        """Adapt the lcd_bus i2c wrapper to the machine.I2C-style API the
        codec drivers expect (writeto_mem/readfrom_mem_into)."""

        def __init__(self, bus, dev_id):
            self._dev = i2c.I2C.Device(bus=bus, dev_id=dev_id, reg_bits=8)

        def writeto_mem(self, addr, reg, data):
            self._dev.write_mem(reg, data)

        def readfrom_mem_into(self, addr, reg, buf):
            self._dev.read_mem(reg, buf=buf)

    _es7210 = es7210_drv.ES7210(_CodecI2C(i2c_bus, ES7210_ADDR))
    _es7210.configure(sample_rate_hz=16000, mclk_ratio=256, gain_db=30)
except Exception as error:
    _es7210 = None
    logger.warning("T-Deck microphone ADC unavailable: %s", error)

if _es7210:
    AudioManager.add(
        AudioManager.Input(
            name="Microphone",
            kind="i2s",
            channels=1,
            i2s_pins={"mck": MIC_MCLK, "sck": MIC_SCK, "ws": MIC_LRCK, "sd_in": MIC_DIN},
            preferred_sample_rate=16000,
        )
    )

# === SD CARD (shares the display's SPI bus) ===
try:
    from mpos import SDCardManager
    SDCardManager.init(spi_bus=spi_bus, cs_pin=SDCARD_CS)
except Exception as error:
    logger.warning("T-Deck SD card init failed: %s", error)

# === BATTERY (GPIO4 behind a 1:2 divider) ===
def adc_to_voltage(adc_value):
    return 0.001651 * adc_value + 0.08709

BatteryManager.init_adc(BATTERY_ADC, adc_to_voltage)

# === LORA (SX1262, shares the display's SPI bus) ===
try:
    # cs=RADIO_CS: the SPI hardware asserts CS for each transfer and the adapter sends
    # each command as one transfer, so a display flush on this shared bus cannot land
    # between a command's bytes.
    lora_spi_device = machine.SPI.Device(
        spi_bus=spi_bus, freq=8000000, cs=RADIO_CS, polarity=0, phase=0,
        firstbit=machine.SPI.Device.MSB, bits=8,
    )
    from mpos.lora_spi import make_radio
    from mpos import LoRaManager
    LoRaManager.tcxoVoltage = 1.8  # the radio will not tune with a higher or lower TCXO supply
    LoRaManager.radioChip = make_radio(
        lora_spi_device,
        irq=RADIO_DIO1,
        busy=RADIO_BUSY,
        reset=RADIO_RST,
        dio2_rf_sw=True,
        tcxo_millivolts=int(LoRaManager.tcxoVoltage * 1000),
    )
except Exception as error:
    logger.warning("T-Deck LoRa init failed: %s", error)

# === GPS (T-Deck Plus; a Grove GPS on the original T-Deck) ===
def gps_connected(rx_pin=GPS_RX, samples=20):
    """A GPS module drives its TX (our RX) high while idle. On the original
    T-Deck the pin is an unconnected Grove line, which the pull-down holds low.
    Any high sample means a module is driving it."""
    rx = Pin(rx_pin, Pin.IN, Pin.PULL_DOWN)
    try:
        return any(rx.value() for _ in range(samples))
    finally:
        rx.init(Pin.IN, pull=None)


has_gps = gps_connected()
if has_gps:
    from mpos import GPSManager
    GPSManager.txPin = Pin(GPS_TX, Pin.OUT, value=1)  # UART idle level: a low line is a break to the GPS
    GPSManager.rxPin = Pin(GPS_RX, Pin.IN)
    GPSManager.connectionType = "uart"
    GPSManager.connectionSpeed = 38400

logger.info("LilyGO T-Deck%s initialized", " Plus (GPS)" if has_gps else " (no GPS)")
