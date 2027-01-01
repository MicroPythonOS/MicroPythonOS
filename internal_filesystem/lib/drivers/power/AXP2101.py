'''
@license MIT License

Copyright (c) 2022 lewis he

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

@file      AXP2101.py
@author    Lewis He (lewishe@outlook.com)
@date      2022-10-20

'''

# Trimmed copy of XPowersLib's MicroPython AXP2101 driver:
# https://github.com/lewisxhe/XPowersLib/tree/master/Micropython/src
# commit 830eb6b (pre-release V0.3.4). Only the methods and constants
# MicroPythonOS needs are kept; copy any other one from that commit (see
# README.md in this directory).

from .I2CInterface import I2CInterface


_AXP2101_STATUS1 = const(0x00)
_AXP2101_STATUS2 = const(0x01)
_AXP2101_IC_TYPE = const(0x03)
_AXP2101_DATA_BUFFER1 = const(0x04)
_AXP2101_DATA_BUFFER2 = const(0x05)
_AXP2101_DATA_BUFFER3 = const(0x06)
_AXP2101_DATA_BUFFER4 = const(0x07)
_AXP2101_DATA_BUFFER_SIZE = const(4)
_AXP2101_COMMON_CONFIG = const(0x10)
_AXP2101_BATFET_CTRL = const(0x12)
_AXP2101_DIE_TEMP_CTRL = const(0x13)
_AXP2101_MIN_SYS_VOL_CTRL = const(0x14)
_AXP2101_INPUT_VOL_LIMIT_CTRL = const(0x15)
_AXP2101_INPUT_CUR_LIMIT_CTRL = const(0x16)
_AXP2101_RESET_FUEL_GAUGE = const(0x17)
_AXP2101_CHARGE_GAUGE_WDT_CTRL = const(0x18)
_AXP2101_WDT_CTRL = const(0x19)
_AXP2101_LOW_BAT_WARN_SET = const(0x1A)
_AXP2101_PWRON_STATUS = const(0x20)
_AXP2101_PWROFF_STATUS = const(0x21)
_AXP2101_PWROFF_EN = const(0x22)
_AXP2101_DC_OVP_UVP_CTRL = const(0x23)
_AXP2101_VOFF_SET = const(0x24)
_AXP2101_PWROK_SEQU_CTRL = const(0x25)
_AXP2101_SLEEP_WAKEUP_CTRL = const(0x26)
_AXP2101_IRQ_OFF_ON_LEVEL_CTRL = const(0x27)
_AXP2101_FAST_PWRON_SET0 = const(0x28)
_AXP2101_FAST_PWRON_SET1 = const(0x29)
_AXP2101_FAST_PWRON_SET2 = const(0x2A)
_AXP2101_FAST_PWRON_CTRL = const(0x2B)
_AXP2101_ADC_CHANNEL_CTRL = const(0x30)
_AXP2101_ADC_DATA_RELUST0 = const(0x34)
_AXP2101_ADC_DATA_RELUST1 = const(0x35)
_AXP2101_ADC_DATA_RELUST2 = const(0x36)
_AXP2101_ADC_DATA_RELUST3 = const(0x37)
_AXP2101_ADC_DATA_RELUST4 = const(0x38)
_AXP2101_ADC_DATA_RELUST5 = const(0x39)
_AXP2101_ADC_DATA_RELUST6 = const(0x3A)
_AXP2101_ADC_DATA_RELUST7 = const(0x3B)
_AXP2101_ADC_DATA_RELUST8 = const(0x3C)
_AXP2101_ADC_DATA_RELUST9 = const(0x3D)
# INTERRUPT REGISTER
_AXP2101_INTEN1 = const(0x40)
_AXP2101_INTEN2 = const(0x41)
_AXP2101_INTEN3 = const(0x42)
# INTERRUPT STATUS REGISTER
_AXP2101_INTSTS1 = const(0x48)
_AXP2101_INTSTS2 = const(0x49)
_AXP2101_INTSTS3 = const(0x4A)
_AXP2101_INTSTS_CNT = const(3)
_AXP2101_TS_PIN_CTRL = const(0x50)
_AXP2101_TS_HYSL2H_SET = const(0x52)
_AXP2101_TS_LYSL2H_SET = const(0x53)
_AXP2101_VLTF_CHG_SET = const(0x54)
_AXP2101_VHLTF_CHG_SET = const(0x55)
_AXP2101_VLTF_WORK_SET = const(0x56)
_AXP2101_VHLTF_WORK_SET = const(0x57)
_AXP2101_JIETA_EN_CTRL = const(0x58)
_AXP2101_JIETA_SET0 = const(0x59)
_AXP2101_JIETA_SET1 = const(0x5A)
_AXP2101_JIETA_SET2 = const(0x5B)
_AXP2101_IPRECHG_SET = const(0x61)
_AXP2101_ICC_CHG_SET = const(0x62)
_AXP2101_ITERM_CHG_SET_CTRL = const(0x63)
_AXP2101_CV_CHG_VOL_SET = const(0x64)
_AXP2101_THE_REGU_THRES_SET = const(0x65)
_AXP2101_CHG_TIMEOUT_SET_CTRL = const(0x67)
_AXP2101_BAT_DET_CTRL = const(0x68)
_AXP2101_CHGLED_SET_CTRL = const(0x69)
_AXP2101_BTN_VOL_MIN = const(2600)
_AXP2101_BTN_VOL_MAX = const(3300)
_AXP2101_BTN_VOL_STEPS = const(100)
_AXP2101_BTN_BAT_CHG_VOL_SET = const(0x6A)
_AXP2101_DC_ONOFF_DVM_CTRL = const(0x80)
_AXP2101_DC_FORCE_PWM_CTRL = const(0x81)
_AXP2101_DC_VOL0_CTRL = const(0x82)
_AXP2101_DC_VOL1_CTRL = const(0x83)
_AXP2101_DC_VOL2_CTRL = const(0x84)
_AXP2101_DC_VOL3_CTRL = const(0x85)
_AXP2101_DC_VOL4_CTRL = const(0x86)
_AXP2101_LDO_ONOFF_CTRL0 = const(0x90)
_AXP2101_LDO_ONOFF_CTRL1 = const(0x91)
_AXP2101_LDO_VOL0_CTRL = const(0x92)
_AXP2101_LDO_VOL1_CTRL = const(0x93)
_AXP2101_LDO_VOL2_CTRL = const(0x94)
_AXP2101_LDO_VOL3_CTRL = const(0x95)
_AXP2101_LDO_VOL4_CTRL = const(0x96)
_AXP2101_LDO_VOL5_CTRL = const(0x97)
_AXP2101_LDO_VOL6_CTRL = const(0x98)
_AXP2101_LDO_VOL7_CTRL = const(0x99)
_AXP2101_LDO_VOL8_CTRL = const(0x9A)
_AXP2101_BAT_PARAMS = const(0xA1)
_AXP2101_FUEL_GAUGE_CTRL = const(0xA2)
_AXP2101_BAT_PERCENT_DATA = const(0xA4)
# DCDC 1~5
_AXP2101_DCDC1_VOL_MIN = const(1500)
_AXP2101_DCDC1_VOL_MAX = const(3400)
_AXP2101_DCDC1_VOL_STEPS = const(100)
_AXP2101_DCDC2_VOL1_MIN = const(500)
_AXP2101_DCDC2_VOL1_MAX = const(1200)
_AXP2101_DCDC2_VOL2_MIN = const(1220)
_AXP2101_DCDC2_VOL2_MAX = const(1540)
_AXP2101_DCDC2_VOL_STEPS1 = const(10)
_AXP2101_DCDC2_VOL_STEPS2 = const(20)
_AXP2101_DCDC2_VOL_STEPS1_BASE = const(0)
_AXP2101_DCDC2_VOL_STEPS2_BASE = const(71)
_AXP2101_DCDC3_VOL1_MIN = const(500)
_AXP2101_DCDC3_VOL1_MAX = const(1200)
_AXP2101_DCDC3_VOL2_MIN = const(1220)
_AXP2101_DCDC3_VOL2_MAX = const(1540)
_AXP2101_DCDC3_VOL3_MIN = const(1600)
_AXP2101_DCDC3_VOL3_MAX = const(3400)
_AXP2101_DCDC3_VOL_MIN = const(500)
_AXP2101_DCDC3_VOL_MAX = const(3400)
_AXP2101_DCDC3_VOL_STEPS1 = const(10)
_AXP2101_DCDC3_VOL_STEPS2 = const(20)
_AXP2101_DCDC3_VOL_STEPS3 = const(100)
_AXP2101_DCDC3_VOL_STEPS1_BASE = const(0)
_AXP2101_DCDC3_VOL_STEPS2_BASE = const(71)
_AXP2101_DCDC3_VOL_STEPS3_BASE = const(88)
_AXP2101_DCDC4_VOL1_MIN = const(500)
_AXP2101_DCDC4_VOL1_MAX = const(1200)
_AXP2101_DCDC4_VOL2_MIN = const(1220)
_AXP2101_DCDC4_VOL2_MAX = const(1840)
_AXP2101_DCDC4_VOL_STEPS1 = const(10)
_AXP2101_DCDC4_VOL_STEPS2 = const(20)
_AXP2101_DCDC4_VOL_STEPS1_BASE = const(0)
_AXP2101_DCDC4_VOL_STEPS2_BASE = const(71)
_AXP2101_DCDC5_VOL_1200MV = const(1200)
_AXP2101_DCDC5_VOL_VAL = const(0x19)
_AXP2101_DCDC5_VOL_MIN = const(1400)
_AXP2101_DCDC5_VOL_MAX = const(3700)
_AXP2101_DCDC5_VOL_STEPS = const(100)
_AXP2101_VSYS_VOL_THRESHOLD_MIN = const(2600)
_AXP2101_VSYS_VOL_THRESHOLD_MAX = const(3300)
_AXP2101_VSYS_VOL_THRESHOLD_STEPS = const(100)
# ALDO 1~4
_AXP2101_ALDO1_VOL_MIN = const(500)
_AXP2101_ALDO1_VOL_MAX = const(3500)
_AXP2101_ALDO1_VOL_STEPS = const(100)
_AXP2101_ALDO2_VOL_MIN = const(500)
_AXP2101_ALDO2_VOL_MAX = const(3500)
_AXP2101_ALDO2_VOL_STEPS = const(100)
_AXP2101_ALDO3_VOL_MIN = const(500)
_AXP2101_ALDO3_VOL_MAX = const(3500)
_AXP2101_ALDO3_VOL_STEPS = const(100)
_AXP2101_ALDO4_VOL_MIN = const(500)
_AXP2101_ALDO4_VOL_MAX = const(3500)
_AXP2101_ALDO4_VOL_STEPS = const(100)
# BLDO 1~2
_AXP2101_BLDO1_VOL_MIN = const(500)
_AXP2101_BLDO1_VOL_MAX = const(3500)
_AXP2101_BLDO1_VOL_STEPS = const(100)
_AXP2101_BLDO2_VOL_MIN = const(500)
_AXP2101_BLDO2_VOL_MAX = const(3500)
_AXP2101_BLDO2_VOL_STEPS = const(100)
# CPUSLDO
_AXP2101_CPUSLDO_VOL_MIN = const(500)
_AXP2101_CPUSLDO_VOL_MAX = const(1400)
_AXP2101_CPUSLDO_VOL_STEPS = const(50)
# DLDO 1~2
_AXP2101_DLDO1_VOL_MIN = const(500)
_AXP2101_DLDO1_VOL_MAX = const(3400)
_AXP2101_DLDO1_VOL_STEPS = const(100)
_AXP2101_DLDO2_VOL_MIN = const(500)
_AXP2101_DLDO2_VOL_MAX = const(3400)
_AXP2101_DLDO2_VOL_STEPS = const(100)

AXP2101_SLAVE_ADDRESS = const(0x34)
XPOWERS_AXP2101_CHIP_ID = const(0x4A)


class AXP2101(I2CInterface):

    # ARGS ARGS ARGS ARGS ARGS ARGS ARGS ARGS ARGS

    """Precharge current limit values"""
    XPOWERS_AXP2101_PRECHARGE_50MA = const(2)

    """Charging termination of current limit"""
    XPOWERS_AXP2101_CHG_ITERM_25MA = const(1)

    """VBUS voltage limit values"""
    XPOWERS_AXP2101_VBUS_VOL_LIM_4V36 = const(6)

    """Power button press shutdown time values"""
    XPOWERS_POWEROFF_4S = const(0)

    """Power on time value when the power button is pressed"""
    XPOWERS_POWERON_512MS = const(1)

    """Charging voltage limit values"""
    XPOWERS_AXP2101_CHG_VOL_4V2 = const(3)

    """Charging current limit values"""
    XPOWERS_AXP2101_CHG_CUR_125MA = const(5)

    """VBUS current limit values"""
    XPOWERS_AXP2101_VBUS_CUR_LIM_900MA = const(2)

    """PMU interrupt control mask values"""

    # SOC drop to Warning Level1 IRQ(socwl1_irq) enable
    XPOWERS_AXP2101_WARNING_LEVEL1_IRQ = const(1 << 6)

    # POWERON Long PRESS IRQ(ponlp_irq) enable
    XPOWERS_AXP2101_PKEY_LONG_IRQ = const(1 << 10)
    # POWERON Short PRESS IRQ(ponsp_irq_en) enable
    XPOWERS_AXP2101_PKEY_SHORT_IRQ = const(1 << 11)
    XPOWERS_AXP2101_VBUS_REMOVE_IRQ = const(
        1 << 14)  # VBUS Remove IRQ(vremove_irq) enabl
    # VBUS Insert IRQ(vinsert_irq) enable
    XPOWERS_AXP2101_VBUS_INSERT_IRQ = const(1 << 15)

    XPOWERS_AXP2101_BAT_CHG_START_IRQ = const(
        1 << 19)  # Charger start IRQ(chgst_irq) enable
    # Battery charge done IRQ(chgdn_irq) enable
    XPOWERS_AXP2101_BAT_CHG_DONE_IRQ = const(1 << 20)
    XPOWERS_AXP2101_ALL_IRQ = const(0xFFFFFFFF)

    def __init__(self, i2c_bus: I2C, addr: int = AXP2101_SLAVE_ADDRESS) -> None:
        super().__init__(i2c_bus, addr)
        print('AXP2101 __init__')
        self.statusRegister = [0] * _AXP2101_INTSTS_CNT
        self.intRegister = [0] * _AXP2101_INTSTS_CNT

        if self.getChipID() != XPOWERS_AXP2101_CHIP_ID:
            raise RuntimeError(
                "Failed to find %s - check your wiring!" % self.__class__.__name__
            )

    # getBatPresentState
    def isBatteryConnect(self) -> bool:
        return bool(super().getRegisterBit(_AXP2101_STATUS1, 3))

    def isCharging(self) -> bool:
        return (super().readRegister(_AXP2101_STATUS2)[0] >> 5) == 0x01

    def isVbusIn(self) -> bool:
        return bool(super().getRegisterBit(_AXP2101_STATUS2, 3) == 0)

    # @brief  Restart the SoC System, POWOFF/POWON and reset the related registers
    def reset(self) -> None:
        super().setRegisterBit(_AXP2101_COMMON_CONFIG, 1)

    # @brief  Set shutdown, calling shutdown will turn off all power channels,
    # only VRTC belongs to normal power supply
    def shutdown(self) -> None:
        super().setRegisterBit(_AXP2101_COMMON_CONFIG, 0)

    # Set the minimum common working voltage of the PMU VBUS input,
    # below this value will turn off the PMU
    def setVbusVoltageLimit(self, opt: int) -> None:
        val = super().readRegister(_AXP2101_INPUT_VOL_LIMIT_CTRL)[0]
        val &= 0xF0
        super().writeRegister(_AXP2101_INPUT_VOL_LIMIT_CTRL, val | (opt & 0x0F))

    # @brief  Set VBUS Current Input Limit.
    # @param   opt: View the related chip type _axp2101_vbus_cur_limit_t enumeration parameters in "Params.hpp"
    def setVbusCurrentLimit(self, opt: int) -> None:
        val = super().readRegister(_AXP2101_INPUT_CUR_LIMIT_CTRL)[0]
        val &= 0xF8
        super().writeRegister(_AXP2101_INPUT_CUR_LIMIT_CTRL, val | (opt & 0x07))

    # @brief  Button Battery charge
    def enableButtonBatteryCharge(self) -> None:
        super().setRegisterBit(_AXP2101_CHARGE_GAUGE_WDT_CTRL, 2)

    # Button battery charge termination voltage setting
    def setButtonBatteryChargeVoltage(self, millivolt: int) -> None:
        if (millivolt % _AXP2101_BTN_VOL_STEPS):
            raise ValueError("Mistake ! Button battery charging step voltage is %u mV" %
                             _AXP2101_BTN_VOL_STEPS)
        if (millivolt < _AXP2101_BTN_VOL_MIN):
            raise ValueError("Mistake ! The minimum charge termination voltage of the coin cell battery is %u mV" %
                             _AXP2101_BTN_VOL_MIN)
        elif (millivolt > _AXP2101_BTN_VOL_MAX):
            raise ValueError("Mistake ! The minimum charge termination voltage of the coin cell battery is %u mV" %
                             _AXP2101_BTN_VOL_MAX)
        val = super().readRegister(_AXP2101_BTN_BAT_CHG_VOL_SET)[0]
        val &= 0xF8
        val |= (int)((millivolt - _AXP2101_BTN_VOL_MIN) /  _AXP2101_BTN_VOL_STEPS)
        super().writeRegister(_AXP2101_BTN_BAT_CHG_VOL_SET, val)

    # @brief Low battery warning threshold 5-20%, 1% per step
    def setLowBatWarnThreshold(self, opt: int) -> None:
        if opt < 5 or opt > 20:
            return
        val = super().readRegister(_AXP2101_LOW_BAT_WARN_SET)[0]
        val &= 0x0F
        super().writeRegister(_AXP2101_LOW_BAT_WARN_SET, val | ((opt - 5) << 4))

    # Set the minimum system operating voltage inside the PMU,
    # below this value will shut down the PMU,Adjustment range 2600mV~3300mV
    def setSysPowerDownVoltage(self, millivolt: int) -> None:
        if (millivolt % _AXP2101_VSYS_VOL_THRESHOLD_STEPS):
            raise ValueError("Mistake ! The steps is must %u mV" %
                             _AXP2101_VSYS_VOL_THRESHOLD_STEPS)
        if (millivolt < _AXP2101_VSYS_VOL_THRESHOLD_MIN):
            raise ValueError("Mistake ! The minimum settable voltage of VSYS is %u mV" %
                             _AXP2101_VSYS_VOL_THRESHOLD_MIN)
        elif (millivolt > _AXP2101_VSYS_VOL_THRESHOLD_MAX):
            raise ValueError("Mistake ! The maximum settable voltage of VSYS is %u mV" %
                             _AXP2101_VSYS_VOL_THRESHOLD_MAX)

        val = super().readRegister(_AXP2101_VOFF_SET)[0]
        val &= 0xF8
        super().writeRegister(_AXP2101_VOFF_SET, val | (int)((millivolt -
                                                              _AXP2101_VSYS_VOL_THRESHOLD_MIN) / _AXP2101_VSYS_VOL_THRESHOLD_STEPS))

    def disableDC2(self) -> None:
        super().clrRegisterBit(_AXP2101_DC_ONOFF_DVM_CTRL, 1)

    def enableDC3(self) -> None:
        super().setRegisterBit(_AXP2101_DC_ONOFF_DVM_CTRL, 2)

    # 0.5~1.2V,10mV/step,71steps
    # 1.22~1.54V,20mV/step,17steps
    # 1.6~3.4V,100mV/step,19steps
    def setDC3Voltage(self, millivolt: int) -> None:
        val = super().readRegister(_AXP2101_DC_VOL2_CTRL)[0]
        val &= 0x80
        if (millivolt >= _AXP2101_DCDC3_VOL1_MIN and millivolt <= _AXP2101_DCDC3_VOL1_MAX):
            if (millivolt % _AXP2101_DCDC3_VOL_STEPS1):
                raise ValueError("Mistake ! The steps is must %umV" %
                                 _AXP2101_DCDC3_VOL_STEPS1)
            super().writeRegister(_AXP2101_DC_VOL2_CTRL, val | (int)((millivolt -
                                                                      _AXP2101_DCDC3_VOL_MIN) / _AXP2101_DCDC3_VOL_STEPS1))
        elif (millivolt >= _AXP2101_DCDC3_VOL2_MIN and millivolt <= _AXP2101_DCDC3_VOL2_MAX):
            if (millivolt % _AXP2101_DCDC3_VOL_STEPS2):
                raise ValueError("Mistake ! The steps is must %umV" %
                                 _AXP2101_DCDC3_VOL_STEPS2)
            val |= (int)(((millivolt - _AXP2101_DCDC3_VOL2_MIN) /
                          _AXP2101_DCDC3_VOL_STEPS2) + _AXP2101_DCDC3_VOL_STEPS2_BASE)
            super().writeRegister(_AXP2101_DC_VOL2_CTRL, val)
        elif (millivolt >= _AXP2101_DCDC3_VOL3_MIN and millivolt <= _AXP2101_DCDC3_VOL3_MAX):
            if (millivolt % _AXP2101_DCDC3_VOL_STEPS3):
                raise ValueError("Mistake ! The steps is must %umV" %
                                 _AXP2101_DCDC3_VOL_STEPS3)
            val |= (int)(((millivolt - _AXP2101_DCDC3_VOL3_MIN) /
                          _AXP2101_DCDC3_VOL_STEPS3) + _AXP2101_DCDC3_VOL_STEPS3_BASE)
            super().writeRegister(_AXP2101_DC_VOL2_CTRL, val)

    def disableDC4(self) -> None:
        super().clrRegisterBit(_AXP2101_DC_ONOFF_DVM_CTRL, 3)

    def disableDC5(self) -> None:
        super().clrRegisterBit(_AXP2101_DC_ONOFF_DVM_CTRL, 4)

    def disableALDO1(self) -> None:
        super().clrRegisterBit(_AXP2101_LDO_ONOFF_CTRL0, 0)

    def enableALDO2(self) -> None:
        super().setRegisterBit(_AXP2101_LDO_ONOFF_CTRL0, 1)

    def setALDO2Voltage(self, millivolt: int) -> None:
        if (millivolt % _AXP2101_ALDO2_VOL_STEPS):
            raise ValueError("Mistake ! The steps is must %u mV" %
                             _AXP2101_ALDO2_VOL_STEPS)
        if (millivolt < _AXP2101_ALDO2_VOL_MIN):
            raise ValueError("Mistake ! ALDO2 minimum output voltage is  %umV" %
                             _AXP2101_ALDO2_VOL_MIN)
        elif (millivolt > _AXP2101_ALDO2_VOL_MAX):
            raise ValueError("Mistake ! ALDO2 maximum output voltage is  %umV" %
                             _AXP2101_ALDO2_VOL_MAX)

        val = super().readRegister(_AXP2101_LDO_VOL1_CTRL)[0] & 0xE0
        val |= (int)((millivolt - _AXP2101_ALDO2_VOL_MIN) /
                     _AXP2101_ALDO2_VOL_STEPS)
        super().writeRegister(_AXP2101_LDO_VOL1_CTRL, val)

    def enableALDO3(self) -> None:
        super().setRegisterBit(_AXP2101_LDO_ONOFF_CTRL0, 2)

    def setALDO3Voltage(self, millivolt: int) -> None:
        if (millivolt % _AXP2101_ALDO3_VOL_STEPS):
            raise ValueError("Mistake ! The steps is must %u mV" %
                             _AXP2101_ALDO3_VOL_STEPS)
        if (millivolt < _AXP2101_ALDO3_VOL_MIN):
            raise ValueError("Mistake ! ALDO3 minimum output voltage is  %umV" %
                             _AXP2101_ALDO3_VOL_MIN)
        elif (millivolt > _AXP2101_ALDO3_VOL_MAX):
            raise ValueError("Mistake ! ALDO3 maximum output voltage is  %umV" %
                             _AXP2101_ALDO3_VOL_MAX)

        val = super().readRegister(_AXP2101_LDO_VOL2_CTRL)[0] & 0xE0
        val |= (int)((millivolt - _AXP2101_ALDO3_VOL_MIN) /
                     _AXP2101_ALDO3_VOL_STEPS)
        super().writeRegister(_AXP2101_LDO_VOL2_CTRL, val)

    def enableALDO4(self) -> None:
        super().setRegisterBit(_AXP2101_LDO_ONOFF_CTRL0, 3)

    def setALDO4Voltage(self, millivolt: int) -> None:
        if (millivolt % _AXP2101_ALDO4_VOL_STEPS):
            raise ValueError("Mistake ! The steps is must %u mV" %
                             _AXP2101_ALDO4_VOL_STEPS)
        if (millivolt < _AXP2101_ALDO4_VOL_MIN):
            raise ValueError("Mistake ! ALDO4 minimum output voltage is  %umV" %
                             _AXP2101_ALDO4_VOL_MIN)
        elif (millivolt > _AXP2101_ALDO4_VOL_MAX):
            raise ValueError("Mistake ! ALDO4 maximum output voltage is  %umV" %
                             _AXP2101_ALDO4_VOL_MAX)
        val = super().readRegister(_AXP2101_LDO_VOL3_CTRL)[0] & 0xE0
        val |= (int)((millivolt - _AXP2101_ALDO4_VOL_MIN) /
                     _AXP2101_ALDO4_VOL_STEPS)
        super().writeRegister(_AXP2101_LDO_VOL3_CTRL, val)

    def enableBLDO1(self) -> None:
        super().setRegisterBit(_AXP2101_LDO_ONOFF_CTRL0, 4)

    def setBLDO1Voltage(self, millivolt: int) -> None:
        if (millivolt % _AXP2101_BLDO1_VOL_STEPS):
            raise ValueError("Mistake ! The steps is must %u mV" %
                             _AXP2101_BLDO1_VOL_STEPS)
        if (millivolt < _AXP2101_BLDO1_VOL_MIN):
            raise ValueError("Mistake ! BLDO1 minimum output voltage is  %umV" %
                             _AXP2101_BLDO1_VOL_MIN)
        elif (millivolt > _AXP2101_BLDO1_VOL_MAX):
            raise ValueError("Mistake ! BLDO1 maximum output voltage is  %umV" %
                             _AXP2101_BLDO1_VOL_MAX)
        val = super().readRegister(_AXP2101_LDO_VOL4_CTRL)[0]
        val &= 0xE0
        val |= (int)((millivolt - _AXP2101_BLDO1_VOL_MIN) /
                     _AXP2101_BLDO1_VOL_STEPS)
        super().writeRegister(_AXP2101_LDO_VOL4_CTRL, val)

    def enableBLDO2(self) -> None:
        super().setRegisterBit(_AXP2101_LDO_ONOFF_CTRL0, 5)

    def setBLDO2Voltage(self, millivolt: int) -> None:
        if (millivolt % _AXP2101_BLDO2_VOL_STEPS):
            raise ValueError("Mistake ! The steps is must %u mV" %
                             _AXP2101_BLDO2_VOL_STEPS)
        if (millivolt < _AXP2101_BLDO2_VOL_MIN):
            raise ValueError("Mistake ! BLDO2 minimum output voltage is  %umV" %
                             _AXP2101_BLDO2_VOL_MIN)
        elif (millivolt > _AXP2101_BLDO2_VOL_MAX):
            raise ValueError("Mistake ! BLDO2 maximum output voltage is  %umV" %
                             _AXP2101_BLDO2_VOL_MAX)
        val = super().readRegister(_AXP2101_LDO_VOL5_CTRL)[0] & 0xE0
        val |= (int)((millivolt - _AXP2101_BLDO2_VOL_MIN) /
                     _AXP2101_BLDO2_VOL_STEPS)
        super().writeRegister(_AXP2101_LDO_VOL5_CTRL, val)

    def disableCPUSLDO(self) -> None:
        super().clrRegisterBit(_AXP2101_LDO_ONOFF_CTRL0, 6)

    def enableDLDO1(self) -> None:
        super().setRegisterBit(_AXP2101_LDO_ONOFF_CTRL0, 7)

    def setDLDO1Voltage(self, millivolt: int) -> None:
        if (millivolt % _AXP2101_DLDO1_VOL_STEPS):
            raise ValueError("Mistake ! The steps is must %u mV" %
                             _AXP2101_DLDO1_VOL_STEPS)
        if (millivolt < _AXP2101_DLDO1_VOL_MIN):
            raise ValueError("Mistake ! DLDO1 minimum output voltage is  %umV" %
                             _AXP2101_DLDO1_VOL_MIN)
        elif (millivolt > _AXP2101_DLDO1_VOL_MAX):
            raise ValueError("Mistake ! DLDO1 maximum output voltage is  %umV" %
                             _AXP2101_DLDO1_VOL_MAX)
        val = super().readRegister(_AXP2101_LDO_VOL7_CTRL)[0] & 0xE0
        val |= (int)((millivolt - _AXP2101_DLDO1_VOL_MIN) /
                     _AXP2101_DLDO1_VOL_STEPS)
        super().writeRegister(_AXP2101_LDO_VOL7_CTRL, val)

    def disableDLDO2(self) -> None:
        super().clrRegisterBit(_AXP2101_LDO_ONOFF_CTRL1, 0)

    # @brief Set the PEKEY power-on long press time.
    # @param  opt: See _press_on_time_t enum for details.
    def setPowerKeyPressOnTime(self, opt: int):
        val = super().readRegister(_AXP2101_IRQ_OFF_ON_LEVEL_CTRL)[0]
        val &= 0xFC
        super().writeRegister(_AXP2101_IRQ_OFF_ON_LEVEL_CTRL, val | opt)

    # @brief Set the PEKEY power-off long press time.
    # @param  opt: See _press_off_time_t enum for details.
    # @retval
    def setPowerKeyPressOffTime(self, opt: int):
        val = super().readRegister(_AXP2101_IRQ_OFF_ON_LEVEL_CTRL)[0]
        val &= 0xF3
        super().writeRegister(_AXP2101_IRQ_OFF_ON_LEVEL_CTRL, val | (opt << 2))

    def enableTemperatureMeasure(self) -> None:
        super().setRegisterBit(_AXP2101_ADC_CHANNEL_CTRL, 4)

    def getTemperature(self) -> float:
        raw = super().readRegisterH6L8(_AXP2101_ADC_DATA_RELUST8, _AXP2101_ADC_DATA_RELUST9)
        return (22.0 + (7274 - raw) / 20.0)

    def enableSystemVoltageMeasure(self) -> None:
        super().setRegisterBit(_AXP2101_ADC_CHANNEL_CTRL, 3)

    def getSystemVoltage(self) -> int:
        return super().readRegisterH6L8(_AXP2101_ADC_DATA_RELUST6, _AXP2101_ADC_DATA_RELUST7)

    def enableVbusVoltageMeasure(self) -> None:
        super().setRegisterBit(_AXP2101_ADC_CHANNEL_CTRL, 2)

    def getVbusVoltage(self) -> int:
        return super().readRegisterH6L8(_AXP2101_ADC_DATA_RELUST4, _AXP2101_ADC_DATA_RELUST5)

    def enableBattVoltageMeasure(self) -> None:
        super().setRegisterBit(_AXP2101_ADC_CHANNEL_CTRL, 0)

    def enableBattDetection(self) -> None:
        super().setRegisterBit(_AXP2101_BAT_DET_CTRL, 0)

    def getBattVoltage(self) -> int:
        if not self.isBatteryConnect():
            return 0
        return super().readRegisterH5L8(_AXP2101_ADC_DATA_RELUST0, _AXP2101_ADC_DATA_RELUST1)

    def getBatteryPercent(self) -> int:
        if not self.isBatteryConnect():
            return -1
        return super().readRegister(_AXP2101_BAT_PERCENT_DATA)[0]

    # @brief 预充电充电电流限制
    # @note  Precharge current limit 25N mA
    # @param   opt: 25  opt
    # # @retval None
    def setPrechargeCurr(self, opt: int) -> None:
        val = super().readRegister(_AXP2101_IPRECHG_SET)[0]
        val &= 0xF0
        super().writeRegister(_AXP2101_IPRECHG_SET, val | opt)

     # @brief Set charge current.
     # @param   opt: See _axp2101_chg_curr_t enum for details.
     # @retval
    def setChargerConstantCurr(self, opt: int) -> None:
        if not 4 <= opt <= 16:
            raise ValueError(
                "Charger Constant Current must be a value within 4-16!")
        val = super().readRegister(_AXP2101_ICC_CHG_SET)[0]
        val &= 0xE0
        super().writeRegister(_AXP2101_ICC_CHG_SET, val | opt)

    # @brief  充电终止电流限制
    # @note   Charging termination of current limit

    def setChargerTerminationCurr(self, opt: int) -> None:
        val = super().readRegister(_AXP2101_ITERM_CHG_SET_CTRL)[0]
        val &= 0xF0
        super().writeRegister(_AXP2101_ITERM_CHG_SET_CTRL, val | opt)

    # @brief Set charge target voltage.
    # @param   opt: See _axp2101_chg_vol_t enum for details.

    def setChargeTargetVoltage(self, opt: int) -> None:
        if not 1 <= opt <= 5:
            raise ValueError(
                "Charger target voltage must be a value within 0-3!")
        val = super().readRegister(_AXP2101_CV_CHG_VOL_SET)[0]
        val &= 0xFC
        super().writeRegister(_AXP2101_CV_CHG_VOL_SET, val | opt)

    #  Interrupt status/control functions
    def getIrqStatus(self) -> int:
        self.statusRegister = super().readRegister(_AXP2101_INTSTS1, 3)
        return (self.statusRegister[0] << 16) | (self.statusRegister[1] << 8) | (self.statusRegister[2])

    # @brief  Clear interrupt controller state.
    def clearIrqStatus(self) -> None:
        for _ in range(2):
            for i in range(0, _AXP2101_INTSTS_CNT):
                super().writeRegister(_AXP2101_INTSTS1 + i, 0xFF)
            pending = super().readRegister(_AXP2101_INTSTS1, _AXP2101_INTSTS_CNT)
            if not any(pending):
                break
        for i in range(0, _AXP2101_INTSTS_CNT):
            self.statusRegister[i] = 0

    # @brief  Enable PMU interrupt control mask .
    # @param   opt: View the related chip type _axp2101_irq_t enumeration parameters in "Params.hpp"
    def enableIRQ(self, opt: int, debug=False) -> None:
        self._setInterruptImpl(opt, True, debug)

    # @brief  Disable PMU interrupt control mask .
    # @param   opt: View the related chip type _axp2101_irq_t enumeration parameters in "Params.hpp"
    def disableIRQ(self, opt: int, debug=False) -> None:
        self._setInterruptImpl(opt, False, debug)

    def isDropWarningLevel1Irq(self) -> bool:
        mask = self.XPOWERS_AXP2101_WARNING_LEVEL1_IRQ
        if self.intRegister[0] & mask:
            return super()._IS_BIT_SET(self.statusRegister[0], mask)
        else:
            return False

    # IRQ STATUS 1
    def isVbusInsertIrq(self) -> bool:
        mask = self.XPOWERS_AXP2101_VBUS_INSERT_IRQ >> 8
        if self.intRegister[1] & mask:
            return super()._IS_BIT_SET(self.statusRegister[1], mask)
        else:
            return False

    def isVbusRemoveIrq(self) -> bool:
        mask = self.XPOWERS_AXP2101_VBUS_REMOVE_IRQ >> 8
        if self.intRegister[1] & mask:
            return super()._IS_BIT_SET(self.statusRegister[1], mask)
        else:
            return False

    def isPekeyShortPressIrq(self) -> bool:
        mask = self.XPOWERS_AXP2101_PKEY_SHORT_IRQ >> 8
        if self.intRegister[1] & mask:
            return super()._IS_BIT_SET(self.statusRegister[1], mask)
        else:
            return False

    def isPekeyLongPressIrq(self) -> bool:
        mask = self.XPOWERS_AXP2101_PKEY_LONG_IRQ >> 8
        if self.intRegister[1] & mask:
            return super()._IS_BIT_SET(self.statusRegister[1], mask)
        else:
            return False

    def getChipID(self) -> int:
        return super().readRegister(_AXP2101_IC_TYPE)[0]

    def __to_bin(self, value, num) -> str:
        bin_chars = ""
        tmp = value
        for i in range(num):
            bin_char = bin(tmp % 2)[-1]
            tmp = tmp // 2
            bin_chars = bin_char + bin_chars
        return bin_chars.upper()

    def _setInterruptImpl(self, opts: int, enable: bool, debug: bool) -> None:
        if debug:
            print(("DISABLE", "ENABLE ")[enable], end='')
            print(': HEX:{:#08X}'.format(opts), end='')
            print(' BIN:', end='')
            print(self.__to_bin(opts, 64))
        if (opts & 0x0000FF):
            value = opts & 0xFF
            if debug:
                print('write in ints0 0b{0}'.format(self.__to_bin(value, 8)))
            data = super().readRegister(_AXP2101_INTEN1)[0]
            self.intRegister[0] = ((data & (~value)), (data | value))[enable]
            super().writeRegister(_AXP2101_INTEN1, self.intRegister[0])
        if (opts & 0x00FF00):
            value = (opts >> 8) & 0xFF
            if debug:
                print('write in ints1 0b{0}'.format(self.__to_bin(value, 8)))
            data = super().readRegister(_AXP2101_INTEN2)[0]
            self.intRegister[1] = ((data & (~value)), (data | value))[enable]
            super().writeRegister(_AXP2101_INTEN2, self.intRegister[1])
        if (opts & 0xFF0000):
            value = (opts >> 16) & 0xFF
            if debug:
                print('write in ints2 0b{0}'.format(self.__to_bin(value, 8)))
            data = super().readRegister(_AXP2101_INTEN3)[0]
            self.intRegister[2] = ((data & (~value)), (data | value))[enable]
            super().writeRegister(_AXP2101_INTEN3, self.intRegister[2])
