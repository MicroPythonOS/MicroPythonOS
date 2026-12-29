"""
Initial author: https://github.com/jedie
https://docs.micropython.org/en/latest/library/bluetooth.html
"""

import time

import sys

import lvgl as lv
from micropython import const
from mpos import Activity, BLEManager, TaskManager

# Scan for 5 seconds,
SCAN_DURATION_MS = const(5000)  # Duration of each BLE scan in milliseconds
# with very low interval/window (to maximize detection rate):
INTERVAL_US = const(30000)
WINDOW_US = const(30000)

_OWNER = "com.micropythonos.scan_bluetooth"

# Column layout: key, title, width percentage
_COLUMNS = (
    ("pos", "#", 8),
    ("mac", "MAC", 26),
    ("rssi", "RSSI", 13),
    ("last", "Last", 13),
    ("count", "Cnt", 10),
    ("name", "Name", 30),
)


class ScanBluetooth(Activity):
    def onCreate(self):
        self.simulation_mode = BLEManager.is_simulation()

        main_content = lv.obj()
        main_content.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        main_content.set_style_pad_all(5, 0)
        main_content.set_size(lv.pct(100), lv.pct(100))

        info_column = lv.obj(main_content)
        info_column.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        info_column.set_style_pad_all(2, 0)
        info_column.set_size(lv.pct(100), lv.SIZE_CONTENT)

        self.info_label = lv.label(info_column)
        self.info_label.set_style_text_font(lv.font_montserrat_14, 0)
        if self.simulation_mode:
            self.info("Bluetooth simulation mode")
        else:
            self.info("Bluetooth ready")

        header_row = lv.obj(main_content)
        header_row.set_flex_flow(lv.FLEX_FLOW.ROW)
        header_row.set_style_pad_all(2, 0)
        header_row.set_style_pad_gap(4, 0)
        header_row.set_size(lv.pct(100), lv.SIZE_CONTENT)
        self._create_header(header_row)

        self.rows_container = lv.obj(main_content)
        self.rows_container.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        self.rows_container.set_style_flex_grow(1, 0)
        self.rows_container.set_style_pad_all(2, 0)
        self.rows_container.set_style_pad_gap(2, 0)
        self.rows_container.set_size(lv.pct(100), lv.SIZE_CONTENT)
        self.rows_container.add_flag(lv.obj.FLAG.SCROLLABLE)

        self.scan_count = 0
        self.scanning = False
        self._ble_acquired = False
        self.mac2column = {}
        self.mac2counts = {}
        self.mac2name = {}
        self.mac2last_seen = {}
        self.row_widgets = {}

        self.setContentView(main_content)

    def _create_header(self, parent):
        for key, title, width in _COLUMNS:
            label = lv.label(parent)
            label.set_text(title)
            label.set_size(lv.pct(width), lv.SIZE_CONTENT)
            label.set_style_text_font(lv.font_montserrat_12, 0)

    def _get_or_create_row(self, addr):
        labels = self.row_widgets.get(addr)
        if labels:
            return labels
        row = lv.obj(self.rows_container)
        row.set_flex_flow(lv.FLEX_FLOW.ROW)
        row.set_style_pad_all(2, 0)
        row.set_style_pad_gap(4, 0)
        row.set_size(lv.pct(100), lv.SIZE_CONTENT)
        labels = {}
        for key, title, width in _COLUMNS:
            label = lv.label(row)
            label.set_text("")
            label.set_size(lv.pct(width), lv.SIZE_CONTENT)
            label.set_style_text_font(lv.font_montserrat_12, 0)
            labels[key] = label
        self.row_widgets[addr] = labels
        return labels

    def info(self, text):
        print(text)
        if self.simulation_mode:
            text = "Simulation mode\n%s" % text
        self.info_label.set_text(text)

    async def ble_scan(self):
        while self.scanning:
            print("async scan for %sms..." % SCAN_DURATION_MS)
            BLEManager.start_scan(SCAN_DURATION_MS, INTERVAL_US, WINDOW_US, True)
            await TaskManager.sleep_ms(SCAN_DURATION_MS + 500)

    def onResume(self, screen):
        super().onResume(screen)

        self.info("Activating Bluetooth...")
        try:
            acquired = BLEManager.acquire(_OWNER)
        except OSError as e:
            self.info("Bluetooth unavailable: %s" % e)
            return
        if not acquired:
            self.scanning = False
            self.info("Bluetooth in use by another app")
            return
        self._ble_acquired = True
        BLEManager.register_irq(self.ble_irq_handler)

        self.scanning = True
        TaskManager.create_task(self.ble_scan())

    def onPause(self, screen):
        super().onPause(screen)

        self.scanning = False
        if not self._ble_acquired:
            return
        self._ble_acquired = False

        self.info("Stop scanning...")
        try:
            BLEManager.stop_scan()
        except Exception:
            pass
        BLEManager.unregister_irq(self.ble_irq_handler)
        self.info("Deactivating BLE...")
        try:
            BLEManager.release(_OWNER)
        except Exception:
            pass
        self.info("BLE deactivated")

    def update_last_seen(self):
        current_time = int(time.time())
        for addr, last_seen in self.mac2last_seen.items():
            last_seen_sec = int(current_time - last_seen)
            labels = self.row_widgets.get(addr)
            if labels:
                labels["last"].set_text("%ss" % last_seen_sec)

    def ble_irq_handler(self, event, data):
        try:
            if event == BLEManager.IRQ_SCAN_RESULT:
                addr_type, addr, adv_type, rssi, adv_data = data
                addr = BLEManager.mac_str(addr)
                print("addr=%s rssi=%s len(adv_data)=%s" % (addr, rssi, len(adv_data)))
                self.mac2last_seen[addr] = int(time.time())
                parsed = BLEManager.ad_parse(adv_data)
                ad_name = parsed.get(BLEManager.AD_TYPE_COMPLETE_NAME)
                if ad_name is None:
                    ad_name = parsed.get(BLEManager.AD_TYPE_SHORT_NAME)
                if isinstance(ad_name, list):
                    ad_name = ad_name[0] if ad_name else None
                if ad_name:
                    name = str(ad_name, "utf-8")
                    self.mac2name[addr] = name
                else:
                    name = self.mac2name.get(addr, "Unknown")

                if not (column_index := self.mac2column.get(addr)):
                    column_index = len(self.mac2column) + 1
                    self.mac2column[addr] = column_index
                    self.mac2counts[addr] = 1
                else:
                    self.mac2counts[addr] += 1

                labels = self._get_or_create_row(addr)
                labels["pos"].set_text(str(column_index))
                labels["mac"].set_text(addr)
                labels["rssi"].set_text("%s dBm" % rssi)
                labels["last"].set_text("0s")
                labels["count"].set_text(str(self.mac2counts[addr]))
                labels["name"].set_text(name)
            elif event == BLEManager.IRQ_SCAN_DONE:
                self.update_last_seen()
                self.scan_count += 1
                self.info(
                    "%s unique devices (Scan %s)" % (len(self.mac2column), self.scan_count)
                )
            else:
                print("Ignored BLE event=%s" % event)
        except Exception as e:
            sys.print_exception(e)
            print("Error in BLE IRQ handler event=%s: %s" % (event, e))
