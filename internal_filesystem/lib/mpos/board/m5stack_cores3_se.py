# Hardware initialization for M5Stack CoreS3 SE
# Manufacturer's website at https://docs.m5stack.com/en/core/M5CoreS3%20SE
# ESP32-S3, 16MB Flash, 8MB quad PSRAM
# Display: ILI9342C 320x240 SPI
# Touch: FT6336U (I2C 0x38)
# Power: AXP2101 (I2C 0x34)
# IO expander: AW9523B (I2C 0x58), has the reset lines
# Speaker: AW88298 (I2C 0x36, I2S)
# Mic: ES7210 (I2C 0x40, I2S)
# RTC: BM8563 (I2C 0x51)
#
# The PSRAM is quad, and the display and audio are on GPIO33-37, which octal
# PSRAM uses. So this board needs the esp32s3-quad build, not the esp32s3 one.
#
# The TF card slot is not supported: its MISO is the display's DC line (GPIO35).
#
# Power-up values are from M5Stack's M5GFX and M5Unified.

import logging

logger = logging.getLogger(__name__)

if __debug__: logger.debug("m5stack_cores3_se.py initialization")

import time

import drivers.display.ili9341 as ili9341
import drivers.indev.ft6x36 as ft6x36
import i2c
import lcd_bus
import lvgl as lv
import machine
import mpos.ui
from drivers.io_expander.aw9523 import AW9523
from drivers.power.AXP2101 import AXP2101
from micropython import const
from mpos import AudioManager, BatteryManager, InputManager, PowerManager, TimeZone

I2C_SDA = const(12)
I2C_SCL = const(11)
I2C_FREQ = const(400000)
I2C_INT = const(21)  # AW9523B INTN

SPI_BUS = const(1)  # SPI2
SPI_FREQ = const(40000000)
LCD_SCLK = const(36)
LCD_MOSI = const(37)
LCD_DC = const(35)
LCD_CS = const(3)
LCD_TYPE = const(2)  # ILI9341 type 2

TFT_HOR_RES = const(320)
TFT_VER_RES = const(240)

I2S_MCLK = const(0)
I2S_BCLK = const(34)
I2S_LRCK = const(33)
I2S_DATA_OUT = const(13)
I2S_DATA_IN = const(14)

# AW9523B pins
EXP_TOUCH_RESET = const(0)   # P0_0
EXP_SPEAKER_RESET = const(2) # P0_2
EXP_LCD_RESET = const(9)     # P1_1
EXP_TOUCH_INT = const(10)    # P1_2
EXP_BOOST_ENABLE = const(15) # P1_7
EXP_INPUTS = const(0x0C18)   # P0_3, P0_4, P1_2, P1_3

AXP_LDO_ENABLE = const(0x90)
AXP_DLDO1_VOLTAGE = const(0x99)

# Shared by everything on the board that has a control bus
i2c_bus = i2c.I2C.Bus(host=0, scl=I2C_SCL, sda=I2C_SDA, freq=I2C_FREQ, use_locks=False)

# === POWER (AXP2101) ===
pmu = AXP2101(i2c_bus)
pmu.writeRegister(0x23, pmu.readRegister(0x23)[0] & 0xE0)  # a short dip does not switch the board off
for _reg, _value in (
    (0x92, 13),              # ALDO1 1.8 V: speaker amplifier
    (0x93, 28),              # ALDO2 3.3 V: microphones
    (0x94, 28),              # ALDO3 3.3 V
    (0x95, 28),              # ALDO4 3.3 V: TF card slot
    (AXP_LDO_ENABLE, 0x3F),  # all but DLDO1, the backlight, which waits for the display
    (0x27, 0x00),            # power key: on after 128 ms, off after 4 s
    (0x69, 0x11),            # charge LED
    (0x10, 0x30),            # common configuration
    (0x30, 0x0F),            # measure the voltages
):
    pmu.writeRegister(_reg, _value)
pmu.setChargeTargetVoltage(3)  # 4.2 V
pmu.setRegisterBit(0x50, 4)    # TS has no thermistor here, so charge without it
pmu.setLowBatWarnThreshold(5)

BatteryManager.read_raw_adc = lambda *args: 0
BatteryManager.has_battery = lambda *args: pmu.isBatteryConnect()
BatteryManager.get_battery_percentage = pmu.getBatteryPercent
BatteryManager.read_battery_voltage = lambda *args: pmu.getBattVoltage() / 1000
BatteryManager.is_charging = lambda *args: pmu.isCharging()
BatteryManager.is_usb_present = lambda *args: pmu.isVbusIn()
BatteryManager.pmu = pmu

# === IO EXPANDER (AW9523B) ===
expander = AW9523(i2c_bus)
expander.set_output(EXP_TOUCH_RESET, True)
expander.set_output(EXP_SPEAKER_RESET, False)
expander.set_output(EXP_BOOST_ENABLE, True)
expander.set_output(EXP_LCD_RESET, False)
expander.configure(EXP_INPUTS)
time.sleep_ms(10)
expander.set_output(EXP_LCD_RESET, True)
time.sleep_ms(120)

# === DISPLAY (ILI9342C) ===
try:
    spi_bus = machine.SPI.Bus(host=SPI_BUS, mosi=LCD_MOSI, sck=LCD_SCLK)
except Exception as e:
    logger.error("Error initializing SPI bus: %s" % (e))
    if __debug__: logger.debug("Attempting hard reset in 3sec...")
    time.sleep(3)
    machine.reset()

display_bus = lcd_bus.SPIBus(spi_bus=spi_bus, freq=SPI_FREQ, dc=LCD_DC, cs=LCD_CS)

_BUFFER_SIZE = const(28800)  # 320 x 45 pixels
fb1 = display_bus.allocate_framebuffer(_BUFFER_SIZE, lcd_bus.MEMORY_INTERNAL | lcd_bus.MEMORY_DMA)
fb2 = display_bus.allocate_framebuffer(_BUFFER_SIZE, lcd_bus.MEMORY_INTERNAL | lcd_bus.MEMORY_DMA)


class ILI9341(ili9341.ILI9341):  # init() finds its module by this name
    """Landscape panel. The AXP2101's DLDO1 powers the backlight."""

    _ORIENTATION_TABLE = (
        0x00,
        0x40 | 0x20,  # _MADCTL_MX | _MADCTL_MV
        0x80 | 0x40,  # _MADCTL_MY | _MADCTL_MX
        0x80 | 0x20,  # _MADCTL_MY | _MADCTL_MV
    )
    _backlight_percent = 0

    def set_backlight(self, value):
        value = max(0, min(100, int(value)))
        if value:
            pmu.writeRegister(AXP_DLDO1_VOLTAGE, 20 + (value * 8 + 50) // 100)  # 2.5-3.3 V
            pmu.setRegisterBit(AXP_LDO_ENABLE, 7)
        else:
            pmu.clrRegisterBit(AXP_LDO_ENABLE, 7)
        self._backlight_percent = value

    def get_backlight(self):
        return self._backlight_percent


mpos.ui.main_display = ILI9341(
    data_bus=display_bus,
    frame_buffer1=fb1,
    frame_buffer2=fb2,
    display_width=TFT_HOR_RES,
    display_height=TFT_VER_RES,
    color_space=lv.COLOR_FORMAT.RGB565,
    color_byte_order=ili9341.BYTE_ORDER_BGR,
    rgb565_byte_swap=True,
)
mpos.ui.main_display.init(LCD_TYPE)
mpos.ui.main_display.set_power(True)
mpos.ui.main_display.set_color_inversion(True)
mpos.ui.main_display.set_backlight(100)

# === TOUCH (FT6336U) ===
touch_dev = i2c.I2C.Device(bus=i2c_bus, dev_id=ft6x36.I2C_ADDR, reg_bits=ft6x36.BITS)
indev = ft6x36.FT6x36(touch_dev, startup_rotation=lv.DISPLAY_ROTATION._0)
InputManager.register_indev(indev)

# === RTC (BM8563, the same registers as a PCF8563) ===
try:
    import drivers.rtc.pcf8563 as pcf8563

    _rtc = pcf8563.PCF8563(i2c_bus)
    _clock_stopped = i2c_bus.readfrom_mem(pcf8563.I2C_ADDR, pcf8563.REG_SEC, 1)[0] & 0x80
    _dt = _rtc.datetime()
    if not _clock_stopped and 2024 <= _dt[0] < 2100:  # the chip can hold nonsense until it is set
        machine.RTC().datetime(_dt + (0,))
    TimeZone.rtc = _rtc
except Exception as e:
    logger.error("RTC init failed: %s" % (e))

# === AUDIO (AW88298 speaker amplifier, ES7210 microphones) ===
try:
    import drivers.codec.aw88298 as aw88298

    _amp = aw88298.AW88298(i2c_bus)

    def _speaker_on():
        expander.set_output(EXP_SPEAKER_RESET, True)
        time.sleep_ms(2)
        _amp.enable()

    def _speaker_off():
        _amp.disable()
        expander.set_output(EXP_SPEAKER_RESET, False)

    AudioManager.add(
        AudioManager.Output(
            name="Speaker",
            kind="i2s",
            i2s_pins={
                "sck": I2S_BCLK,
                "ws": I2S_LRCK,
                "sd": I2S_DATA_OUT,
            },
            on_sample_rate=_amp.set_sample_rate,
            on_open=_speaker_on,
            on_close=_speaker_off,
        )
    )
except Exception as e:
    logger.error("Speaker init failed: %s" % (e))

try:
    import drivers.codec.es7210 as es7210

    es7210.ES7210(i2c_bus).configure(sample_rate_hz=16000)
    AudioManager.add(
        AudioManager.Input(
            name="Microphone",
            kind="i2s",
            i2s_pins={
                "mck": I2S_MCLK,
                "sck": I2S_BCLK,
                "ws": I2S_LRCK,
                "sd_in": I2S_DATA_IN,
            },
            preferred_sample_rate=16000,
        )
    )
except Exception as e:
    logger.error("Microphone init failed: %s" % (e))


# === POWER OFF AND SLEEP ===
def power_off():
    pmu.shutdown()


def prepare_suspend():
    """The display and its backlight have their own power, so they stay on in
    deep sleep unless they are switched off here."""
    mpos.ui.main_display.set_backlight(0)
    mpos.ui.main_display.set_power(False)
    import esp32
    if PowerManager.is_wake_source_enabled(PowerManager.WAKE_TOUCH):
        expander.enable_interrupts(1 << EXP_TOUCH_INT)
        esp32.wake_on_ext0(pin=machine.Pin(I2C_INT, machine.Pin.IN), level=0)
    else:
        esp32.wake_on_ext0(pin=None)


PowerManager.register_wake_source(PowerManager.WAKE_TOUCH, "Touch", default=True)

if __debug__: logger.debug("m5stack_cores3_se.py finished")
