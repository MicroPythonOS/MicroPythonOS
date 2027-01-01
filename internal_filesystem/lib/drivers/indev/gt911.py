# Copyright (c) 2024 - 2025 Kevin G. Schlosser

# this driver uses a special i2c bus implimentation I have written.
# This implimentation takes into consideration the ESP32 and it having
# threading available. It also has some convience methods built into it
# that figure out what is wanting to be done automatically.
# read more about it's use in the stub files.

from micropython import const  # NOQA
import pointer_framework
import machine  # NOQA
import time


_CMD_REG = const(0x8040)
_CMD_CHECK_REG = const(0x8046)
_CMD_READ_DATA = const(0x01)

_ESD_CHECK_REG = const(0x8041)

_MODULE_SWITCH_1 = const(0x804D)
_CMD_INT_RISING_EDGE = const(0x00)
_CMD_INT_FALLING_EDGE = const(0x01)
_CMD_INT_LOW_LEVEL = const(0x02)
_CMD_INT_HIGH_LEVEL = const(0x03)

_STATUS_REG = const(0x814E)
_POINT_1_REG = const(0x8150)
_MAX_TOUCH_POINTS = const(5)
_TOUCH_POINT_SIZE = const(8)

_PRODUCT_ID_REG = const(0x8140)
_FIRMWARE_VERSION_REG = const(0x8144)
_VENDOR_ID_REG = const(0x814A)

_X_CORD_RES_REG = const(0x8146)
_Y_CORD_RES_REG = const(0x8148)

#I2C_ADDR = 0x5D
I2C_ADDR = 0x14
BITS = 16

_ADDR2 = const(0x14)

_USE_INTERRUPTS = False # Interrupt handler based? Or just polling?


def parse_touch_points(buf, count):
    points = []
    for index in range(count):
        offset = index * _TOUCH_POINT_SIZE
        x = buf[offset] | (buf[offset + 1] << 8)
        y = buf[offset + 2] | (buf[offset + 3] << 8)
        size = buf[offset + 4] | (buf[offset + 5] << 8)
        if not (x or y or size):
            continue
        points.append((index, x, y))
    return points


class GT911(pointer_framework.PointerDriver):

    def _read_reg(self, reg, num_bytes=None, buf=None):
        self._tx_buf[0] = reg >> 8
        self._tx_buf[1] = reg & 0xFF
        try:
            if num_bytes is not None:
                buf = self._rx_byte if num_bytes == 1 else self._rx_mv[:num_bytes]
            self._device.write_readinto(self._tx_addr, buf)
        except Exception as e:
            print(f"GT911 _read_reg got exception: {e}")

    def _write_reg(self, reg, value=None, buf=None):
        try:
            if value is not None:
                self._tx_buf[0] = value
                self._device.write_mem(reg, self._tx_byte)
            elif buf is not None:
                self._device.write_mem(reg, buf)
        except Exception as e:
            print(f"GT911 _write_reg got exception: {e}")

    def __init__(
        self,
        device,
        reset_pin=None,
        interrupt_pin=None,
        touch_cal=None,
        startup_rotation=pointer_framework.lv.DISPLAY_ROTATION._0,  # NOQA
        debug=False
    ):
        self._tx_buf = bytearray(3)
        self._tx_addr = memoryview(self._tx_buf)[:2]
        self._tx_byte = self._tx_addr[:1]
        self._rx_buf = bytearray(1 + _MAX_TOUCH_POINTS * _TOUCH_POINT_SIZE)
        self._rx_mv = memoryview(self._rx_buf)
        self._rx_byte = self._rx_mv[:1]

        self._device = device

        self._interrupt_flag = False
        self._touch_points = []
        self._multi_touch_active = False

        if isinstance(reset_pin, int):
            reset_pin = machine.Pin(reset_pin, machine.Pin.OUT)

        if isinstance(interrupt_pin, int) and _USE_INTERRUPTS:
            interrupt_pin = machine.Pin(interrupt_pin, machine.Pin.IN)
        elif isinstance(interrupt_pin, int):
            interrupt_pin = machine.Pin(interrupt_pin, machine.Pin.OUT)
        # else: INT not wired to the MCU (e.g. Waveshare ESP32-P4 4.3), leave it None

        self._reset_pin = reset_pin
        self._interrupt_pin = interrupt_pin

        self.hw_reset()
        super().__init__(
            touch_cal=touch_cal, startup_rotation=startup_rotation, debug=debug
        )

    def _interrupt_handler(self, pin):
        """Interrupt handler called when touch event occurs"""
        self._interrupt_flag = True

    def hw_reset(self):
        self._last_coords = (self.RELEASED, 0, 0)
        self._touch_points = []
        self._multi_touch_active = False
        if self._reset_pin:
            if self._interrupt_pin:
                self._interrupt_pin.init(self._interrupt_pin.OUT)
                self._interrupt_pin(0)
            self._reset_pin(0)
            time.sleep_ms(10)  # NOQA
            if self._interrupt_pin:
                self._interrupt_pin(1) # causes it to stay on 0x14 address
                #self._interrupt_pin(0) # causes it to go to 0x5D address
            time.sleep_ms(1)  # NOQA
            self._reset_pin(1)
            time.sleep_ms(5)  # NOQA
            if self._interrupt_pin:
                self._interrupt_pin(0)
            time.sleep_ms(50)  # NOQA
            if self._interrupt_pin and _USE_INTERRUPTS:
                self._interrupt_pin.init(mode=self._interrupt_pin.IN)
            time.sleep_ms(50)  # NOQA

        self._write_reg(_ESD_CHECK_REG, 0x00)
        self._write_reg(_CMD_CHECK_REG, _CMD_READ_DATA)
        self._write_reg(_CMD_REG, _CMD_READ_DATA)

        self._read_reg(_PRODUCT_ID_REG, 4)

        product_id = ''
        for item in self._rx_buf[:4]:
            try:
                product_id += chr(item)
            except:  # NOQA
                break

        print('Touch Product id:', product_id)

        self._read_reg(_FIRMWARE_VERSION_REG, 2)
        print(
            'Touch Firmware version:',
            hex(self._rx_buf[0] + (self._rx_buf[1] << 8))
            )

        self._read_reg(_VENDOR_ID_REG, 1)
        print(f'Touch Vendor id: 0x{hex(self._rx_buf[0])[2:].upper()}')
        x, y = self.hw_size
        print(f'Touch resolution: width={x}, height={y}')

        # Set up interrupt handler if interrupt pin is available
        if self._interrupt_pin and _USE_INTERRUPTS:
            self._interrupt_pin.irq(trigger=machine.Pin.IRQ_FALLING, handler=self._interrupt_handler)
            # Setting _MODULE_SWITCH_1 will "hang" the touch input after a second or 2 of initial swipe
            #self._write_reg(_MODULE_SWITCH_1, _CMD_INT_FALLING_EDGE) # stops working
            #self._write_reg(_MODULE_SWITCH_1, _CMD_INT_RISING_EDGE) # stops working
            # Unknown IRQ_LOW_LEVEL:
            #self._interrupt_pin.irq(trigger=machine.Pin.IRQ_LOW_LEVEL, handler=self._interrupt_handler)
            #self._write_reg(_MODULE_SWITCH_1, _CMD_INT_LOW_LEVEL)

    @property
    def hw_size(self):
        self._read_reg(_X_CORD_RES_REG, 2)
        x = self._rx_buf[0] + (self._rx_buf[1] << 8)

        self._read_reg(_Y_CORD_RES_REG, 2)
        y = self._rx_buf[0] + (self._rx_buf[1] << 8)

        return x, y

    @property
    def firmware_config(self):
        try:
            import gt911_extension
        except ImportError:
            raise ImportError(
                'you need to upload the gt911_extension.py file to the MCU'
            )
        return gt911_extension.GT911Extension(self, self._device)

    def _get_coords(self):
        # If interrupt pin is available, only fetch data when interrupt flag is set
        if self._interrupt_pin and not self._interrupt_flag and _USE_INTERRUPTS:
            return None if self._multi_touch_active else self._last_coords

        # Clear interrupt flag before reading
        if self._interrupt_pin and _USE_INTERRUPTS:
            self._interrupt_flag = False
            #self._write_reg(_MODULE_SWITCH_1, _CMD_INT_FALLING_EDGE)
            #print("[GT911] Interrupt-triggered read")

        self._rx_buf[0] = 0
        self._read_reg(_STATUS_REG, 1)
        if not (self._rx_buf[0] & 0x80):
            return None if self._multi_touch_active else self._last_coords

        touch_cnt = min(self._rx_buf[0] & 0x0F, _MAX_TOUCH_POINTS)
        if touch_cnt:
            self._read_reg(_POINT_1_REG, touch_cnt * _TOUCH_POINT_SIZE)
            self._touch_points = parse_touch_points(self._rx_buf, touch_cnt)
        else:
            self._touch_points = []

        self._write_reg(_STATUS_REG, 0x00)
        if not self._touch_points:
            self._last_coords = (self.RELEASED, self._last_coords[1], self._last_coords[2])

        if len(self._touch_points) >= 2:
            if not self._multi_touch_active:
                self._multi_touch_active = True
                self._indev_drv.wait_release()
            return None

        if self._multi_touch_active:
            if not self._touch_points:
                self._multi_touch_active = False
            return None

        if self._touch_points:
            _, x, y = self._touch_points[0]
            self._last_coords = (self.PRESSED, x, y)

        return self._last_coords

    def get_touches(self):
        touches = []
        for point_id, x, y in self._touch_points:
            logical_x, logical_y = self._calc_coords(x, y)
            touches.append((point_id, logical_x, logical_y))
        return touches

    def get_touch_count(self):
        return len(self._touch_points)
