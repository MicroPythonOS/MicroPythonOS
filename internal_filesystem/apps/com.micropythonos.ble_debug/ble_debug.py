"""BLE Debug - Bluetooth Low Energy swiss-army tool built on BLEManager."""

import logging
import time

import lvgl as lv
from mpos import Activity, BLEManager, DisplayMetrics, MposKeyboard, SharedPreferences

logger = logging.getLogger(__name__)

_APP_FULLNAME = "com.micropythonos.ble_debug"
_OWNER = "com.micropythonos.ble_debug"

_DEBUG_SERVICE = 0xB2E4
_DEBUG_CHAR = 0xB2E5
_ADV_SERVICE = 0xB2E4

_MAX_SCAN_ROWS = 32
_MAX_LOG_LINES = 40

_TABS = ("Scan", "Adv", "Server", "Client", "Log")


def _fmt_bytes(data, limit=24):
    if data is None:
        return "-"
    if isinstance(data, str):
        data = data.encode("utf-8")
    raw = bytes(data)
    if not raw:
        return "(empty)"
    shown = raw[:limit]
    text = " ".join("%02x" % b for b in shown)
    if len(raw) > limit:
        text += " ... (%d B)" % len(raw)
    try:
        printable = str(shown, "utf-8")
        if printable and all(32 <= ord(c) < 127 for c in printable):
            if len(raw) > limit:
                return text + " '%s...'" % printable
            return text + " '%s'" % printable
    except Exception:
        pass
    return text


def _ad_type_label(ad_type):
    if ad_type == BLEManager.AD_TYPE_FLAGS:
        return "Flags"
    if ad_type == BLEManager.AD_TYPE_SERVICE_UUID_16_INCOMPLETE:
        return "UUID16 (inc)"
    if ad_type == BLEManager.AD_TYPE_SERVICE_UUID_16_COMPLETE:
        return "UUID16"
    if ad_type == BLEManager.AD_TYPE_SERVICE_UUID_32_INCOMPLETE:
        return "UUID32 (inc)"
    if ad_type == BLEManager.AD_TYPE_SERVICE_UUID_32_COMPLETE:
        return "UUID32"
    if ad_type == BLEManager.AD_TYPE_SERVICE_UUID_128_INCOMPLETE:
        return "UUID128 (inc)"
    if ad_type == BLEManager.AD_TYPE_SERVICE_UUID_128_COMPLETE:
        return "UUID128"
    if ad_type == BLEManager.AD_TYPE_SHORT_NAME:
        return "Short name"
    if ad_type == BLEManager.AD_TYPE_COMPLETE_NAME:
        return "Name"
    if ad_type == BLEManager.AD_TYPE_MANUFACTURER:
        return "Manufacturer"
    return "0x%02x" % ad_type


class BLEDebug(Activity):
    def onCreate(self):
        self.app_name = getattr(self, "appFullName", None) or _APP_FULLNAME
        self._prefs = SharedPreferences(self.app_name)
        self._ble_started = False
        self._scan_rows = {}
        self._scan_info = {}
        self._scan_order = []
        self._log_lines = []
        self._server_handle = None
        self._server_value = b"ble-debug-ready"
        self._server_connections = set()
        self._echo = False
        self._client = None
        self._selected_addr_type = 0
        self._irq_handler_ref = self._irq_handler

        root = lv.obj()
        root.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        root.set_style_pad_all(DisplayMetrics.pct_of_width(2), 0)
        root.set_style_pad_gap(DisplayMetrics.pct_of_width(1), 0)
        root.set_size(lv.pct(100), lv.pct(100))

        header = lv.obj(root)
        header.set_flex_flow(lv.FLEX_FLOW.ROW)
        header.set_size(lv.pct(100), lv.SIZE_CONTENT)
        header.set_style_pad_all(0, 0)
        title = lv.label(header)
        title.set_text("BLE Debug")
        title.set_style_text_font(lv.font_montserrat_14, 0)
        self.status_label = lv.label(header)
        self.status_label.set_text("Starting...")
        self.status_label.set_style_text_font(lv.font_montserrat_12, 0)
        self.status_label.set_style_text_align(lv.TEXT_ALIGN.RIGHT, 0)
        self.status_label.set_width(lv.pct(70))

        tab_row = lv.obj(root)
        tab_row.set_flex_flow(lv.FLEX_FLOW.ROW)
        tab_row.set_size(lv.pct(100), lv.SIZE_CONTENT)
        tab_row.set_style_pad_all(0, 0)
        tab_row.set_style_pad_gap(2, 0)
        self.tab_buttons = {}
        for name in _TABS:
            btn, _ = self._make_button(
                tab_row,
                name,
                lambda n=name: self._select_tab(n),
                width=lv.pct(19),
                height=DisplayMetrics.pct_of_height(11),
            )
            self.tab_buttons[name] = btn

        self.content = lv.obj(root)
        self.content.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        self.content.set_size(lv.pct(100), lv.pct(1))
        self.content.set_style_flex_grow(1, 0)
        self.content.set_style_pad_all(0, 0)
        self.content.set_style_pad_gap(2, 0)

        self.panels = {}
        self._build_scan_panel()
        self._build_adv_panel()
        self._build_server_panel()
        self._build_client_panel()
        self._build_log_panel()
        self._select_tab("Scan")

        self.setContentView(root)

    def _make_button(self, parent, text, callback, width=None, height=None):
        btn = lv.button(parent)
        if width is not None or height is not None:
            btn.set_size(
                width if width is not None else lv.SIZE_CONTENT,
                height if height is not None else lv.SIZE_CONTENT,
            )
        lbl = lv.label(btn)
        lbl.set_text(text)
        lbl.set_style_text_font(lv.font_montserrat_12, 0)
        lbl.center()
        btn.add_event_cb(lambda event: callback(), lv.EVENT.CLICKED, None)
        return btn, lbl

    def _make_row(self, parent):
        row = lv.obj(parent)
        row.set_flex_flow(lv.FLEX_FLOW.ROW)
        row.set_size(lv.pct(100), lv.SIZE_CONTENT)
        row.set_style_pad_all(0, 0)
        row.set_style_pad_gap(2, 0)
        return row

    def _make_label(self, parent, text="", font=None):
        lbl = lv.label(parent)
        lbl.set_text(text)
        lbl.set_style_text_font(font or lv.font_montserrat_12, 0)
        lbl.set_width(lv.pct(100))
        lbl.set_long_mode(lv.label.LONG_MODE.WRAP)
        return lbl

    def _make_input_row(self, parent, label_text, default_text=""):
        row = self._make_row(parent)
        lbl = lv.label(row)
        lbl.set_text(label_text)
        lbl.set_style_text_font(lv.font_montserrat_12, 0)
        lbl.set_width(DisplayMetrics.pct_of_width(17))
        ta = lv.textarea(row)
        ta.set_one_line(True)
        ta.set_text(default_text)
        ta.set_style_text_font(lv.font_montserrat_12, 0)
        ta.set_width(DisplayMetrics.pct_of_width(77))
        ta.set_height(DisplayMetrics.pct_of_height(9))
        return ta

    def _make_keyboard(self, parent, textareas):
        kb = MposKeyboard(parent)
        kb.add_flag(lv.obj.FLAG.HIDDEN)
        for ta in textareas:
            ta.add_event_cb(
                lambda event, t=ta, k=kb: k.set_textarea(t),
                lv.EVENT.CLICKED,
                None,
            )
        for ta in textareas:
            # Register MposKeyboard's own CLICKED -> show_keyboard hook after
            # our retarget handler, so a tap retargets first and shows once.
            kb.set_textarea(ta)
        return kb

    def _new_panel(self, name):
        panel = lv.obj(self.content)
        panel.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        panel.set_size(lv.pct(100), lv.pct(100))
        panel.set_style_pad_all(0, 0)
        panel.set_style_pad_gap(2, 0)
        panel.add_flag(lv.obj.FLAG.SCROLLABLE)
        panel.add_flag(lv.obj.FLAG.HIDDEN)
        self.panels[name] = panel
        return panel

    def _build_scan_panel(self):
        panel = self._new_panel("Scan")
        row = self._make_row(panel)
        self.scan_btn, self.scan_btn_label = self._make_button(
            row, "Start Scan", self._toggle_scan, width=DisplayMetrics.pct_of_width(28)
        )
        self.scan_count_label = lv.label(row)
        self.scan_count_label.set_text("0 devices")
        self.scan_count_label.set_style_text_font(lv.font_montserrat_12, 0)
        self.scan_count_label.set_width(DisplayMetrics.pct_of_width(42))
        self._make_button(row, "Clear Scan", self._clear_scan, width=DisplayMetrics.pct_of_width(25))
        self.scan_info_label = self._make_label(panel, "Tap a device to inspect")
        self.scan_list = lv.obj(panel)
        self.scan_list.set_flex_flow(lv.FLEX_FLOW.COLUMN)
        self.scan_list.set_width(lv.pct(100))
        self.scan_list.set_style_flex_grow(1, 0)
        self.scan_list.set_style_pad_all(0, 0)
        self.scan_list.set_style_pad_gap(1, 0)
        self.scan_list.add_flag(lv.obj.FLAG.SCROLLABLE)

    def _build_adv_panel(self):
        panel = self._new_panel("Adv")
        self.own_mac_label = self._make_label(panel, "MAC: ...")
        saved_name = "MPOS-BLE"
        try:
            saved = self._prefs.get_string("adv_name", "")
            if saved:
                saved_name = saved
        except Exception:
            pass
        self.adv_name_input = self._make_input_row(panel, "Name", saved_name)
        row = self._make_row(panel)
        self.adv_btn, self.adv_btn_label = self._make_button(
            row, "Start Advertising", self._toggle_advertise, width=DisplayMetrics.pct_of_width(52)
        )
        self.adv_status_label = lv.label(row)
        self.adv_status_label.set_text("Stopped")
        self.adv_status_label.set_style_text_font(lv.font_montserrat_12, 0)
        self.adv_status_label.set_width(DisplayMetrics.pct_of_width(44))
        self.adv_hex_label = self._make_label(panel, "Payload: -")
        self._adv_keyboard = self._make_keyboard(panel, [self.adv_name_input])

    def _build_server_panel(self):
        panel = self._new_panel("Server")
        self.server_status_label = self._make_label(panel, "Not registered")
        self.server_centrals_label = self._make_label(panel, "Centrals: 0")
        self.server_last_write_label = self._make_label(panel, "Last write: -")
        row = self._make_row(panel)
        self._make_button(row, "Notify", self._server_notify, width=DisplayMetrics.pct_of_width(28))
        self.echo_btn, self.echo_btn_label = self._make_button(
            row, "Echo: Off", self._toggle_echo, width=DisplayMetrics.pct_of_width(30)
        )
        self._make_button(row, "Reset value", self._server_reset_value, width=DisplayMetrics.pct_of_width(34))
        self.server_hint_label = self._make_label(
            panel, "Service B2E4 / Char B2E5 (read, write, notify)"
        )

    def _build_client_panel(self):
        panel = self._new_panel("Client")
        self.client_addr_input = self._make_input_row(panel, "Addr", "aa:bb:cc:dd:ee:01")
        self.client_service_input = self._make_input_row(
            panel, "Svc", "%04X" % _DEBUG_SERVICE
        )
        self.client_char_input = self._make_input_row(panel, "Char", "%04X" % _DEBUG_CHAR)
        self.client_value_input = self._make_input_row(panel, "Value", "hello")
        row = self._make_row(panel)
        self.client_connect_btn, self.client_connect_btn_label = self._make_button(
            row, "Connect", self._toggle_client, width=DisplayMetrics.pct_of_width(34)
        )
        self._make_button(row, "Read", self._client_read, width=DisplayMetrics.pct_of_width(27))
        self._make_button(row, "Write", self._client_write, width=DisplayMetrics.pct_of_width(27))
        self.client_status_label = self._make_label(panel, "Idle")
        self._client_keyboard = self._make_keyboard(
            panel,
            [
                self.client_addr_input,
                self.client_service_input,
                self.client_char_input,
                self.client_value_input,
            ],
        )

    def _build_log_panel(self):
        panel = self._new_panel("Log")
        row = self._make_row(panel)
        self._make_button(row, "Clear Log", self._clear_log, width=DisplayMetrics.pct_of_width(28))
        log_box = lv.obj(panel)
        log_box.set_width(lv.pct(100))
        log_box.set_style_flex_grow(1, 0)
        log_box.set_style_pad_all(0, 0)
        log_box.add_flag(lv.obj.FLAG.SCROLLABLE)
        self.log_label = self._make_label(log_box, "")

    def _select_tab(self, name):
        for tab_name, panel in self.panels.items():
            if tab_name == name:
                panel.remove_flag(lv.obj.FLAG.HIDDEN)
            else:
                panel.add_flag(lv.obj.FLAG.HIDDEN)

    def _now_ms(self):
        if hasattr(time, "ticks_ms"):
            return time.ticks_ms()
        return int(time.time() * 1000)

    def _log(self, message):
        line = "[%d] %s" % (self._now_ms(), message)
        self._log_lines.append(line)
        while len(self._log_lines) > _MAX_LOG_LINES:
            self._log_lines.pop(0)
        if hasattr(self, "log_label"):
            self.log_label.set_text("\n".join(self._log_lines))

    def _clear_log(self):
        self._log_lines = []
        if hasattr(self, "log_label"):
            self.log_label.set_text("")

    def onResume(self, screen):
        super().onResume(screen)
        self._ble_start()

    def _ble_start(self):
        if self._ble_started:
            return
        try:
            acquired = BLEManager.acquire(_OWNER)
        except OSError as e:
            self.status_label.set_text("Bluetooth unavailable")
            self._log("activate failed: %s" % e)
            return
        if not acquired:
            self.status_label.set_text("Bluetooth in use")
            self._log("Bluetooth in use by another app")
            return
        self._ble_started = True
        try:
            _, mac_bytes = BLEManager.get_ble().config("mac")
            mac_str = BLEManager.mac_str(mac_bytes)
        except Exception:
            mac_str = "??:??:??:??:??:??"
        mode = "Simulation" if BLEManager.is_simulation() else "Ready"
        self.status_label.set_text("%s | %s" % (mode, mac_str))
        self.own_mac_label.set_text("MAC: %s" % mac_str)
        self._log("active (%s)" % mode)

        BLEManager.register_irq(self._irq_handler_ref)
        self._setup_server()
        if BLEManager.is_simulation():
            self.client_addr_input.set_text("aa:bb:cc:dd:ee:01")
            self.client_service_input.set_text("%04X" % _DEBUG_SERVICE)
            self.client_char_input.set_text("%04X" % _DEBUG_CHAR)

    def _setup_server(self):
        server = BLEManager.create_gatt_server()
        self._server_handle = None
        try:
            if server.is_registered():
                self.server_status_label.set_text("Server in use")
                self._log("server setup skipped: GATT table already registered")
                return
            server.remove_owner(_OWNER)
            server.add_service(
                _DEBUG_SERVICE,
                [(_DEBUG_CHAR, BLEManager.FLAG_READ | BLEManager.FLAG_WRITE | BLEManager.FLAG_NOTIFY, 128)],
                on_handles=self._on_server_handles,
                owner_tag=_OWNER,
            )
            server.on_write(self._on_server_write)
            server.register()
        except Exception as e:
            self.server_status_label.set_text("Server error: %s" % e)
            self._log("server setup failed: %s" % e)
            return
        handle = self._server_handle
        if handle is None:
            self.server_status_label.set_text("Server: no handle")
            return
        server.on_read(self._on_server_read, handle)
        self._server_value = b"ble-debug-ready"
        try:
            server.write(handle, self._server_value)
        except Exception:
            pass
        self.server_status_label.set_text("Registered, handle %d" % handle)
        self._log("GATT server registered (handle %d)" % handle)

    def _on_server_handles(self, handles):
        if handles:
            self._server_handle = handles[0]

    def _on_server_read(self, conn_handle, value_handle):
        return self._server_value

    def _on_server_write(self, conn_handle, value_handle, value):
        if self._server_handle is not None and value_handle != self._server_handle:
            return
        self._server_value = bytes(value)
        self.server_last_write_label.set_text(
            "Last write [%d]: %s" % (conn_handle, _fmt_bytes(value))
        )
        self._log("server write [%d] handle %d: %s" % (conn_handle, value_handle, _fmt_bytes(value)))
        if self._echo and value_handle == self._server_handle:
            server = BLEManager.get_gatt_server()
            if server is not None and server.is_registered():
                try:
                    server.notify(conn_handle, value_handle, self._server_value)
                except Exception as e:
                    self._log("echo notify failed: %s" % e)

    def _server_notify(self):
        server = BLEManager.get_gatt_server()
        if server is None or not server.is_registered() or self._server_handle is None:
            self._log("notify: server not ready")
            return
        if not self._server_connections:
            self._log("notify: no central connected")
            return
        sent = 0
        for conn_handle in list(self._server_connections):
            try:
                server.notify(conn_handle, self._server_handle, self._server_value)
                sent += 1
            except Exception as e:
                self._log("notify [%d] failed: %s" % (conn_handle, e))
        self._log("notified %d central(s): %s" % (sent, _fmt_bytes(self._server_value)))

    def _server_reset_value(self):
        self._server_value = b"ble-debug-ready"
        server = BLEManager.get_gatt_server()
        if server is not None and server.is_registered() and self._server_handle is not None:
            try:
                server.write(self._server_handle, self._server_value)
            except Exception:
                pass
        self.server_last_write_label.set_text("Last write: - (reset)")
        self._log("server value reset")

    def _toggle_echo(self):
        self._echo = not self._echo
        self.echo_btn_label.set_text("Echo: %s" % ("On" if self._echo else "Off"))
        self._log("echo %s" % ("on" if self._echo else "off"))

    def onPause(self, screen):
        super().onPause(screen)
        self._ble_stop()

    def _ble_stop(self):
        if not self._ble_started:
            return
        self._ble_started = False
        try:
            BLEManager.stop_scan()
        except Exception:
            pass
        try:
            BLEManager.stop_advertising()
        except Exception:
            pass
        self._close_client()
        try:
            BLEManager.unregister_irq(self._irq_handler_ref)
        except Exception:
            pass
        try:
            BLEManager.release(_OWNER)
        except Exception:
            pass
        server = BLEManager.get_gatt_server()
        if server is not None:
            try:
                server.remove_owner(_OWNER)
            except Exception:
                pass
        self._server_handle = None
        self._server_connections = set()
        self._server_status_reset_ui()
        self._adv_status_reset_ui()
        self._scan_status_reset_ui()
        self._client_status_reset_ui()
        self._log("inactive")

    def _server_status_reset_ui(self):
        self.server_status_label.set_text("Not registered")
        self.server_centrals_label.set_text("Centrals: 0")

    def _adv_status_reset_ui(self):
        self.adv_btn_label.set_text("Start Advertising")
        self.adv_status_label.set_text("Stopped")

    def _scan_status_reset_ui(self):
        self.scan_btn_label.set_text("Start Scan")

    def _client_status_reset_ui(self):
        self.client_connect_btn_label.set_text("Connect")
        self.client_status_label.set_text("Idle")

    def _irq_handler(self, event, data):
        if event == BLEManager.IRQ_SCAN_RESULT:
            self._on_scan_result(data)
        elif event == BLEManager.IRQ_SCAN_DONE:
            self._scan_status_reset_ui()
            self._log("scan done")
        elif event == BLEManager.IRQ_CENTRAL_CONNECT:
            conn_handle, addr_type, addr = data
            self._server_connections.add(conn_handle)
            self.server_centrals_label.set_text("Centrals: %d" % len(self._server_connections))
            self._log("central connect %d %s" % (conn_handle, BLEManager.mac_str(addr)))
        elif event == BLEManager.IRQ_CENTRAL_DISCONNECT:
            conn_handle, addr_type, addr = data
            self._server_connections.discard(conn_handle)
            self.server_centrals_label.set_text("Centrals: %d" % len(self._server_connections))
            self._log("central disconnect %d" % conn_handle)
        elif event == BLEManager.IRQ_PERIPHERAL_CONNECT:
            conn_handle, addr_type, addr = data
            self._log("client connect %d %s" % (conn_handle, BLEManager.mac_str(addr)))
        elif event == BLEManager.IRQ_PERIPHERAL_DISCONNECT:
            conn_handle = data[0]
            self._log("client disconnect %d" % conn_handle)

    def _on_scan_result(self, data):
        addr_type, addr, adv_type, rssi, adv_data = data
        addr_str = BLEManager.mac_str(addr)
        parsed = BLEManager.ad_parse(adv_data)
        name_bytes = parsed.get(BLEManager.AD_TYPE_COMPLETE_NAME)
        if name_bytes is None:
            name_bytes = parsed.get(BLEManager.AD_TYPE_SHORT_NAME)
        if isinstance(name_bytes, list):
            name_bytes = name_bytes[0] if name_bytes else None
        existing = self._scan_info.get(addr_str)
        if name_bytes:
            try:
                name = str(name_bytes, "utf-8")
            except Exception:
                name = "?"
        elif existing is not None and existing.get("name") != "<no name>":
            name = existing["name"]
        else:
            name = "<no name>"
        info = {
            "name": name,
            "mac": addr_str,
            "rssi": rssi,
            "addr_type": addr_type,
            "parsed": parsed,
            "adv_data": bytes(adv_data),
        }
        is_new = existing is None
        self._scan_info[addr_str] = info
        if is_new:
            self._scan_order.append(addr_str)
            while len(self._scan_order) > _MAX_SCAN_ROWS:
                old = self._scan_order.pop(0)
                self._scan_info.pop(old, None)
                row = self._scan_rows.pop(old, None)
                if row is not None:
                    try:
                        row["button"].delete()
                    except Exception:
                        pass
            self._log("scan: %s %s %d dBm" % (addr_str, name, rssi))
            self._create_scan_row(addr_str)
        else:
            self._update_scan_row(addr_str)
        self.scan_count_label.set_text("%d devices" % len(self._scan_order))

    def _scan_row_text(self, addr_str):
        info = self._scan_info[addr_str]
        return "%s  %d dBm  %s" % (info["name"], info["rssi"], addr_str)

    def _create_scan_row(self, addr_str):
        btn, lbl = self._make_button(
            self.scan_list,
            self._scan_row_text(addr_str),
            lambda a=addr_str: self._select_device(a),
            width=lv.pct(100),
            height=DisplayMetrics.pct_of_height(10),
        )
        lbl.set_style_text_font(lv.font_montserrat_12, 0)
        self._scan_rows[addr_str] = {"button": btn, "label": lbl}

    def _update_scan_row(self, addr_str):
        row = self._scan_rows.get(addr_str)
        if row is not None:
            row["label"].set_text(self._scan_row_text(addr_str))

    def _select_device(self, addr_str):
        info = self._scan_info.get(addr_str)
        if info is None:
            return
        self._selected_addr_type = info.get("addr_type", 0)
        self.client_addr_input.set_text(addr_str)
        lines = [
            "%s  %s  %d dBm" % (info["name"], info["mac"], info["rssi"]),
        ]
        for ad_type, value in info["parsed"].items():
            values = value if isinstance(value, list) else [value]
            label = _ad_type_label(ad_type)
            for entry in values:
                if ad_type in (BLEManager.AD_TYPE_COMPLETE_NAME, BLEManager.AD_TYPE_SHORT_NAME):
                    try:
                        shown = str(entry, "utf-8")
                    except Exception:
                        shown = _fmt_bytes(entry)
                elif ad_type in (
                    BLEManager.AD_TYPE_SERVICE_UUID_16_COMPLETE,
                    BLEManager.AD_TYPE_SERVICE_UUID_16_INCOMPLETE,
                ) and len(entry) % 2 == 0:
                    parts = []
                    for i in range(0, len(entry), 2):
                        parts.append("%04X" % (entry[i] | (entry[i + 1] << 8)))
                    shown = ",".join(parts)
                else:
                    shown = _fmt_bytes(entry)
                lines.append("%s: %s" % (label, shown))
        if len(lines) > 8:
            lines = lines[:8] + ["..."]
        self.scan_info_label.set_text("\n".join(lines))

    def _toggle_scan(self):
        if BLEManager.is_scanning():
            BLEManager.stop_scan()
            self.scan_btn_label.set_text("Start Scan")
            self._log("scan stopped")
            return
        self._log("scan started")
        try:
            BLEManager.start_scan(0, 30000, 30000, True)
            self.scan_btn_label.set_text("Stop Scan")
        except Exception as e:
            self._log("scan failed: %s" % e)
            self.scan_btn_label.set_text("Start Scan")

    def _clear_scan(self):
        BLEManager.clear_scan_results()
        self.scan_list.clean()
        self._scan_rows = {}
        self._scan_info = {}
        self._scan_order = []
        self.scan_count_label.set_text("0 devices")
        self.scan_info_label.set_text("Tap a device to inspect")

    def _toggle_advertise(self):
        if BLEManager.is_advertising():
            BLEManager.stop_advertising()
            self.adv_status_label.set_text("Stopped")
            self.adv_btn_label.set_text("Start Advertising")
            self._log("advertising stopped")
            return
        name = self.adv_name_input.get_text().strip() or "MPOS-BLE"
        try:
            self._prefs.edit().put_string("adv_name", name).commit()
        except Exception:
            pass
        try:
            adv = BLEManager.ad_build([
                BLEManager.ad_name(name, short=True),
                BLEManager.ad_service_uuid(_ADV_SERVICE),
            ])
            BLEManager.start_advertising(interval_us=100000, connectable=True, adv_data=adv)
        except Exception as e:
            self.adv_status_label.set_text("Error: %s" % e)
            self._log("advertise failed: %s" % e)
            return
        self.adv_hex_label.set_text("Payload: %s" % _fmt_bytes(adv, 31))
        self.adv_status_label.set_text("Advertising")
        self.adv_btn_label.set_text("Stop Advertising")
        self._log("advertising as '%s'" % name)

    def _toggle_client(self):
        if self._client is not None:
            self._close_client()
            self.client_connect_btn_label.set_text("Connect")
            self.client_status_label.set_text("Disconnected")
            self._log("client disconnected")
            return
        addr_text = self.client_addr_input.get_text().strip()
        try:
            addr = BLEManager.mac_bytes(addr_text)
        except Exception:
            self.client_status_label.set_text("Invalid address")
            self._log("invalid address: %s" % addr_text)
            return
        service_text = self.client_service_input.get_text().strip()
        char_text = self.client_char_input.get_text().strip()
        selected = self._scan_info.get(addr_text.lower())
        client = BLEManager.create_gatt_client()
        client.addr_type = selected.get("addr_type", 0) if selected is not None else self._selected_addr_type
        if selected is not None:
            self._selected_addr_type = client.addr_type
        client.addr = addr
        client.target_service_uuid = service_text if service_text else None
        client.target_char_uuid = char_text if char_text else None
        client.on_connect = self._on_client_connect
        client.on_disconnect = self._on_client_disconnect
        client.on_service_done = self._on_client_service_done
        client.on_char_done = self._on_client_char_done
        client.on_write_done = self._on_client_write_done
        client.on_read_done = self._on_client_read_done
        client.on_notify = self._on_client_notify
        client.on_error = self._on_client_error
        self._client = client
        self.client_status_label.set_text("Connecting...")
        self._log("client connecting to %s" % addr_text)
        try:
            client.connect()
        except Exception as e:
            self._client = None
            self._close_client_instance(client)
            self.client_status_label.set_text("Connect failed: %s" % e)
            self._log("connect failed: %s" % e)
            return
        if self._client is client:
            self.client_connect_btn_label.set_text("Disconnect")

    def _close_client_instance(self, client):
        if client is None:
            return
        try:
            client.close()
        except Exception:
            pass

    def _close_client(self):
        client = self._client
        self._client = None
        if client is not None:
            self._close_client_instance(client)

    def _on_client_connect(self, client):
        if client is not self._client:
            return
        self.client_status_label.set_text("Connected")
        self._log("client connected")

    def _on_client_disconnect(self, client):
        if client is self._client:
            self._client = None
            error = client.error
            self._close_client_instance(client)
            self.client_connect_btn_label.set_text("Connect")
            if error:
                self.client_status_label.set_text("Error: %s" % error)
            else:
                self.client_status_label.set_text("Disconnected")
        self._log("client disconnected")

    def _on_client_service_done(self, client):
        if client is self._client:
            self._log("services done: %d" % len(client.services))

    def _on_client_char_done(self, client):
        if client is not self._client:
            return
        handle = client.value_handle
        if handle is None:
            self.client_status_label.set_text("Characteristic not found")
            self._log("characteristic not found")
        else:
            self.client_status_label.set_text("Char handle %d" % handle)
            self._log("char handle %d props 0x%x" % (handle, client.char_props))

    def _on_client_write_done(self, client):
        if client is not self._client:
            return
        if client.last_status == 0:
            self.client_status_label.set_text("Write ok")
            self._log("write ok")
        else:
            self.client_status_label.set_text("Write failed (%d)" % client.last_status)
            self._log("write failed: %d" % client.last_status)

    def _on_client_read_done(self, client, value_handle, payload):
        if client is not self._client:
            return
        if payload is None:
            self.client_status_label.set_text("Read failed (%d)" % client.last_status)
            self._log("read failed: %d" % client.last_status)
        else:
            self.client_status_label.set_text("Read: %s" % _fmt_bytes(payload))
            self._log("read [%d]: %s" % (value_handle, _fmt_bytes(payload)))

    def _on_client_notify(self, client, value_handle, payload):
        if client is not self._client:
            return
        self.client_status_label.set_text("Notify: %s" % _fmt_bytes(payload))
        self._log("notify [%d]: %s" % (value_handle, _fmt_bytes(payload)))

    def _on_client_error(self, client, message):
        if client is not self._client:
            return
        self._log("client error: %s" % message)
        if not client.is_connected:
            self._client = None
            self._close_client_instance(client)
            self.client_connect_btn_label.set_text("Connect")
        self.client_status_label.set_text("Error: %s" % message)

    def _client_read(self):
        client = self._client
        if client is None or not client.is_connected:
            self.client_status_label.set_text("Not connected")
            return
        if client.value_handle is None:
            self.client_status_label.set_text("No characteristic")
            return
        try:
            client.read(client.value_handle)
        except Exception as e:
            self.client_status_label.set_text("Read failed: %s" % e)
            self._log("read failed: %s" % e)

    def _client_write(self):
        client = self._client
        if client is None or not client.is_connected:
            self.client_status_label.set_text("Not connected")
            return
        if client.value_handle is None:
            self.client_status_label.set_text("No characteristic")
            return
        data = self.client_value_input.get_text().encode("utf-8")
        try:
            client.write(client.value_handle, data, response=True)
        except Exception as e:
            self.client_status_label.set_text("Write failed: %s" % e)
            self._log("write failed: %s" % e)

    def onDestroy(self, screen):
        self._ble_stop()
